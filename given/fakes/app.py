"""Fake Slack, fake Drive and a fake customer system, in one small service. Given: do not edit.

They stand in for the systems a real client's desk would write to. Each write is kept in a
SQLite file on its own volume, so it survives a restart of this service, and so does every
Idempotency-Key it has seen: a write sent again with a key it already holds is not done again;
the first answer is returned, marked "replayed".

    POST /slack/chat.postMessage        {"channel", "text"}               -> {"ok", "ts"}
    PUT  /drive/files/{path}            {"content"}                       -> {"ok", "path", "version"}
    GET  /customers?registration_number=62431827                          -> the record, or 404
    GET  /customers/{customer_id}                                         -> the record, or 404
    PUT  /customers/{customer_id}/credit_limit   {"credit_limit"}         -> {"ok", "customer_id", "version"}
    GET  /state                          everything the three systems hold now
    POST /reset                          {} empties Slack and Drive, and sets every customer back to data/customers.json

Every write must be JSON, and a request that carries an Origin header (which a browser adds),
or a Host that is not this service, is refused: a web page open in your browser must not be
able to post to it.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = os.environ.get("FAKES_DB", "/state/fakes.sqlite3")
HOSTS = {"fakes", "localhost", "127.0.0.1"}
SCHEMA = """
create table if not exists slack (ts integer primary key autoincrement, channel text, text text, idempotency_key text);
create table if not exists drive (path text, version integer, content text, idempotency_key text, primary key (path, version));
create table if not exists customers (customer_id text primary key, record text);
create table if not exists customer_writes (n integer primary key autoincrement, customer_id text, credit_limit real,
                                            idempotency_key text);
create table if not exists keys (key text primary key, route text, body text, response text);
"""

app = FastAPI(title="Fakes: Slack, Drive and the customer system")
_lock = threading.Lock()


def _db() -> sqlite3.Connection:
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, isolation_level=None, check_same_thread=False)
    conn.executescript(SCHEMA)
    if conn.execute("select count(*) from customers").fetchone()[0] == 0:
        _seed_customers(conn)
    return conn


def _seed_customers(conn: sqlite3.Connection, how: str = "insert or replace") -> None:
    records = json.loads((ROOT / "data" / "customers.json").read_text())
    sealed = ROOT / "runs" / "sealed" / "customers.json"  # Friday: the customers that came with the sealed folders
    if sealed.exists():
        records |= json.loads(sealed.read_text())
    for customer_id, record in records.items():
        conn.execute(f"{how} into customers values (?, ?)", (customer_id, json.dumps(record)))


def add_new_customers() -> None:
    """When the service starts: customers added to data/customers.json since the volume was made are added,
    and the ones it already holds keep their limits (Thursday)."""
    with _lock:
        conn = _db()
        try:
            _seed_customers(conn, "insert or ignore")
        finally:
            conn.close()


@app.middleware("http")
async def only_from_here(request: Request, call_next):
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
    if host not in HOSTS:
        return JSONResponse({"ok": False, "error": f"Host {host!r} is not this service."}, status_code=403)
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        if "origin" in request.headers:
            return JSONResponse({"ok": False, "error": "Requests from a web page are refused."}, status_code=403)
        if not (request.headers.get("content-type") or "").startswith("application/json"):
            return JSONResponse({"ok": False, "error": "Send JSON (Content-Type: application/json)."}, status_code=415)
    return await call_next(request)


def _once(route: str, body: dict, key: str | None, write) -> dict:
    """Does a write at most once for each Idempotency-Key, in one transaction."""
    with _lock:
        conn = _db()
        try:
            conn.execute("begin immediate")
            if key:
                seen = conn.execute("select route, body, response from keys where key = ?", (key,)).fetchone()
                if seen:
                    conn.execute("rollback")
                    if seen[0] != route or json.loads(seen[1]) != body:
                        raise HTTPException(409, "This Idempotency-Key was used for a different request.")
                    return {**json.loads(seen[2]), "replayed": True}
            response = write(conn)
            if key:
                conn.execute("insert into keys values (?, ?, ?, ?)", (key, route, json.dumps(body), json.dumps(response)))
            conn.execute("commit")
            return response
        except Exception:
            if conn.in_transaction:
                conn.execute("rollback")
            raise
        finally:
            conn.close()


@app.post("/slack/chat.postMessage")
def post_message(body: dict, idempotency_key: str | None = Header(default=None)) -> dict:
    if not isinstance(body.get("channel"), str) or not isinstance(body.get("text"), str):
        raise HTTPException(422, "channel and text are needed")

    def write(conn):
        cur = conn.execute("insert into slack (channel, text, idempotency_key) values (?, ?, ?)",
                           (body["channel"], body["text"], idempotency_key))
        return {"ok": True, "channel": body["channel"], "ts": str(cur.lastrowid)}
    return _once("slack", body, idempotency_key, write)


@app.put("/drive/files/{path:path}")
def put_file(path: str, body: dict, idempotency_key: str | None = Header(default=None)) -> dict:
    if not isinstance(body.get("content"), str):
        raise HTTPException(422, "content is needed")

    def write(conn):
        version = conn.execute("select coalesce(max(version), 0) + 1 from drive where path = ?", (path,)).fetchone()[0]
        conn.execute("insert into drive values (?, ?, ?, ?)", (path, version, body["content"], idempotency_key))
        return {"ok": True, "path": path, "version": version}
    return _once("drive:" + path, body, idempotency_key, write)


def _customer(conn, customer_id: str) -> dict:
    row = conn.execute("select record from customers where customer_id = ?", (customer_id,)).fetchone()
    if not row:
        raise HTTPException(404, f"No customer {customer_id}")
    return {"customer_id": customer_id, **json.loads(row[0])}


@app.get("/customers")
def find_customer(registration_number: str) -> dict:
    conn = _db()
    try:
        for customer_id, record in conn.execute("select customer_id, record from customers"):
            if json.loads(record).get("registration_number") == registration_number:
                return {"customer_id": customer_id, **json.loads(record)}
    finally:
        conn.close()
    raise HTTPException(404, f"No customer with registration number {registration_number}")


@app.get("/customers/{customer_id}")
def get_customer(customer_id: str) -> dict:
    conn = _db()
    try:
        return _customer(conn, customer_id)
    finally:
        conn.close()


@app.put("/customers/{customer_id}/credit_limit")
def set_credit_limit(customer_id: str, body: dict, idempotency_key: str | None = Header(default=None)) -> dict:
    limit = body.get("credit_limit")
    if not isinstance(limit, (int, float)) or isinstance(limit, bool) or limit < 0:
        raise HTTPException(422, "credit_limit must be a number, zero or more")

    def write(conn):
        record = _customer(conn, customer_id)
        record.pop("customer_id")
        record["credit_limit"] = limit
        conn.execute("update customers set record = ? where customer_id = ?", (json.dumps(record), customer_id))
        cur = conn.execute("insert into customer_writes (customer_id, credit_limit, idempotency_key) values (?, ?, ?)",
                           (customer_id, limit, idempotency_key))
        return {"ok": True, "customer_id": customer_id, "credit_limit": limit, "version": cur.lastrowid}
    return _once("customers:" + customer_id, body, idempotency_key, write)


@app.get("/state")
def state() -> dict:
    conn = _db()
    try:
        return {
            "slack": [{"ts": str(r[0]), "channel": r[1], "text": r[2], "idempotency_key": r[3]}
                      for r in conn.execute("select ts, channel, text, idempotency_key from slack order by ts")],
            "drive": [{"path": r[0], "version": r[1], "content": r[2], "idempotency_key": r[3]}
                      for r in conn.execute("select path, version, content, idempotency_key from drive order by path, version")],
            "customer_writes": [{"customer_id": r[0], "credit_limit": r[1], "idempotency_key": r[2]}
                                for r in conn.execute("select customer_id, credit_limit, idempotency_key from customer_writes order by n")],
            "customers": {r[0]: json.loads(r[1]) for r in conn.execute("select customer_id, record from customers order by customer_id")},
        }
    finally:
        conn.close()


@app.post("/reset")
def reset(body: dict) -> dict:
    with _lock:
        conn = _db()
        try:
            conn.executescript("delete from slack; delete from drive; delete from customer_writes; delete from keys; "
                               "delete from customers; delete from sqlite_sequence;")
            _seed_customers(conn)
        finally:
            conn.close()
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn
    add_new_customers()
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("FAKES_PORT", "8099")))
