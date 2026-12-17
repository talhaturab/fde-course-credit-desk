"""The sign-in service: the only place that can sign for a person. Given: do not edit.

It runs in a container of its own (compose.yaml, service signin) and keeps two things nobody else has: the people's
passphrases, as slow hashes, and a private key. Your app, the agent and the MCP servers hold neither.

    docker compose exec signin python -m given.signin set "S. Whitlock"     choose a passphrase for one person
    http://localhost:8098/sign?action=ACT-...                               the page a person signs on

The page reads the draft from the database itself and shows what will be signed: the action, where it goes and every word
of it. The passphrase is typed there, once for each signature. The page sets no cookie: a browser sends a cookie of
localhost to every port of localhost, so the app would receive it too.

A signature is a short signed statement (a JSON Web Token): who, which action, the hash of the exact bytes, what for, until when.
Anybody can check it with the public key from /keys. This service also remembers, in a file the app cannot write, which
signatures were used and which were withdrawn; the executor asks it just before it sends (/redeem).

At a client this service is the company's own sign-in (Entra ID, Okta, ...). The people and the private key are then theirs.
"""
from __future__ import annotations

import getpass
import hashlib
import hmac
import html
import json
import os
import secrets
import sqlite3
import sys
import time
import unicodedata
from pathlib import Path

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

STATE = Path(os.environ.get("SIGNIN_STATE", "/state"))
ISSUER, AUDIENCE = "credit-desk-signin", "credit-desk-executor"
GOOD_FOR = 24 * 3600  # seconds: an approval that has waited a day is asked for again
PURPOSES = {"approve": "Approve", "withdraw": "Withdraw the approval of", "arrived": "Say that this arrived:"}
WHERE = {"slack": "channel", "memo": "path", "customer_update": "customer_id"}  # the field that says where each kind goes
WRONG_ALLOWED, LOCK_SECONDS = 5, 60
SCHEMA = """
create table if not exists people (name text primary key, salt blob, hash blob);
create table if not exists tries (name text primary key, wrong integer, until real);
create table if not exists used (jti text primary key, action text, at real);
create table if not exists withdrawn (action text, before real);
"""
app = FastAPI(title="Sign-in", docs_url=None, redoc_url=None, openapi_url=None)


def _db() -> sqlite3.Connection:
    STATE.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(STATE / "signin.sqlite3", isolation_level=None, timeout=10)
    conn.executescript(SCHEMA)
    return conn


def _key():
    path = STATE / "key.pem"
    if not path.exists():
        STATE.mkdir(parents=True, exist_ok=True)
        pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        path.touch(mode=0o600)
        path.write_bytes(pem)
    return serialization.load_pem_private_key(path.read_bytes(), None)


def _people() -> dict[str, dict]:
    """Read again at every question: a person taken off the list can sign nothing from that moment."""
    path = Path(__file__).resolve().parents[1] / "data" / "approvers.json"
    return {p["name"]: p for p in json.loads(path.read_text())["people"]}


# ---- passphrases ---------------------------------------------------------------------------------

def _slow_hash(passphrase: str, salt: bytes) -> bytes:
    return hashlib.scrypt(passphrase.encode(), salt=salt, n=2 ** 14, r=8, p=1)  # slow on purpose: guessing costs time


def set_passphrase(name: str, passphrase: str) -> None:
    if name not in _people():
        raise SystemExit(f"{name!r} is not on data/approvers.json. The names are: {', '.join(_people())}")
    if len(passphrase) < 8:
        raise SystemExit("At least 8 characters, made up for today. Do not use a password you use anywhere else.")
    salt = secrets.token_bytes(16)
    with _db() as conn:
        conn.execute("insert or replace into people values (?, ?, ?)", (name, salt, _slow_hash(passphrase, salt)))
        conn.execute("delete from tries where name = ?", (name,))


def _is_right(name: str, passphrase: str) -> bool:
    conn = _db()
    conn.execute("begin immediate")  # one try at a time, so that forty guesses sent together count as forty
    try:
        return _try(conn, name, passphrase)
    finally:
        conn.execute("commit")


def _try(conn: sqlite3.Connection, name: str, passphrase: str) -> bool:
    wrong, until = conn.execute("select wrong, until from tries where name = ?", (name,)).fetchone() or (0, 0)
    if until > time.time():
        raise HTTPException(429, f"Too many wrong passphrases for {name}. Try again in a minute.")
    row = conn.execute("select salt, hash from people where name = ?", (name,)).fetchone()
    right = bool(row) and hmac.compare_digest(_slow_hash(passphrase, row[0]), row[1])
    wrong = 0 if right else wrong + 1
    conn.execute("insert or replace into tries values (?, ?, ?)", (name, wrong % WRONG_ALLOWED, time.time() + LOCK_SECONDS if wrong >= WRONG_ALLOWED else 0))
    return right


# ---- signatures ----------------------------------------------------------------------------------

def sign(name: str, action_id: str, sha256: str, purpose: str, kind: str, *, good_for: int = GOOD_FOR) -> str:
    """kind: slack, memo or customer_update. It is signed too, or a signed message could be sent as a credit limit."""
    now = int(time.time())
    return jwt.encode({"iss": ISSUER, "aud": AUDIENCE, "sub": name, "action": action_id, "kind": kind, "sha256": sha256, "purpose": purpose,
                       "iat": now, "signed_at": time.time(), "exp": now + good_for, "jti": secrets.token_hex(8)}, _key(), "RS256")


def redeem(token: str, action_id: str, sha256: str, *, use: bool) -> dict:
    """Is this approval still good, and is this its first use? One transaction, so two executors cannot both be first."""
    try:
        said = jwt.decode(token, _key().public_key(), ["RS256"], issuer=ISSUER, audience=AUDIENCE, options={"require": ["exp", "sub", "jti"]})
    except jwt.ExpiredSignatureError:
        return {"ok": False, "reason": "signature_expired"}
    except jwt.PyJWTError:
        return {"ok": False, "reason": "signature_not_valid"}
    if (said.get("action"), said.get("sha256"), said.get("purpose")) != (action_id, sha256, "approve"):
        return {"ok": False, "reason": "signed_something_else"}
    if said["sub"] not in _people():
        return {"ok": False, "reason": "not_an_approver"}
    conn = _db()
    conn.execute("begin immediate")
    try:
        if conn.execute("select 1 from withdrawn where action = ? and before >= ?", (action_id, said["signed_at"])).fetchone():
            return {"ok": False, "reason": "withdrawn"}
        # Used: this signature, or any other for the same action since this one was made. Two clicks on Sign are one approval.
        first = conn.execute("select 1 from used where jti = ? or (action = ? and at >= ?)", (said["jti"], action_id, said["signed_at"])).fetchone() is None
        if use and first:
            conn.execute("insert into used values (?, ?, ?)", (said["jti"], action_id, time.time()))
        return {"ok": True, "by": said["sub"], "first": first}
    finally:
        conn.execute("commit")


# ---- the two routes the app calls ------------------------------------------------------------------

@app.get("/keys")
def keys() -> dict:
    return {"public_key": _key().public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode(),
            "issuer": ISSUER, "audience": AUDIENCE}


@app.post("/redeem")
def redeem_route(body: dict) -> dict:
    if not all(isinstance(body.get(k), str) for k in ("token", "action_id", "sha256")):
        raise HTTPException(422, "token, action_id and sha256 are needed")
    return redeem(body["token"], body["action_id"], body["sha256"], use=body.get("use") is True)


# ---- the page a person signs on --------------------------------------------------------------------

def _action(action_id: str) -> dict:
    from given import db
    with db.connect() as conn:
        row = conn.execute("select id, run_id, application_id, kind, target, payload, payload_sha, status, "
                           "run_id in (select run_id from eval_runs) as by_eval from actions where id = %s", (action_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"There is no action {action_id}.")
    if hashlib.sha256(row["payload"].encode()).hexdigest() != row["payload_sha"]:
        raise HTTPException(409, "The draft and its hash do not belong together. Sign nothing, and look at the audit log.")
    return row


def _port() -> str:
    return os.environ.get("SIGNIN_PORT", "8098")


@app.middleware("http")
async def only_this_page(request: Request, call_next):
    host = (request.headers.get("host") or "").rsplit(":", 1)[0]
    page = request.url.path == "/sign"
    if host not in ({"localhost", "127.0.0.1"} if page else {"signin", "localhost", "127.0.0.1"}):
        return HTMLResponse(f"Host {html.escape(host)} is not this service.", 403)
    if request.method == "POST":
        origin = request.headers.get("origin")
        if origin not in ({f"http://localhost:{_port()}", f"http://127.0.0.1:{_port()}"} if page else {None}):
            return HTMLResponse("This form was not sent from this page.", 403)
    response = await call_next(request)
    response.headers.update({"Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin",
                             "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self' http://localhost:* http://127.0.0.1:*; frame-ancestors 'none'"})
    return response


def _page(row: dict, purpose: str, problem: str = "") -> str:
    e, payload = html.escape, json.loads(row["payload"])
    words = "\n\n".join(str(payload[k]) for k in ("text", "content") if k in payload) or json.dumps(payload, indent=1, ensure_ascii=False)
    goes_to = str(payload.get(WHERE.get(row["kind"], ""), "nowhere"))  # the field the executor will use, out of what is signed
    strange = sorted(k for kind, k in WHERE.items() if k in payload and kind != row["kind"])
    hidden = {k: v for k, v in payload.items() if k not in ("text", "content")}
    people = "".join(f"<option>{e(n)}</option>" for n in _people())
    unseen = sorted({f"U+{ord(ch):04X}" for ch in words + goes_to if unicodedata.category(ch) in ("Cc", "Cf", "Co", "Zl", "Zp") and ch != "\n"})
    odd = f"<p class=warn role=alert>This text holds characters you cannot see ({', '.join(unseen)}). They can make it look like something else. Do not sign it.</p>" if unseen else ""
    odd += f"<p class=warn role=alert>A {e(row['kind'])} has no business with {', '.join(strange)}. Do not sign it.</p>" if strange else ""
    again = "<p class=warn>This may have been sent before: its last sending got no answer. Look in the channel first.</p>" if _used(row["id"]) else ""
    return f"""<!doctype html><html lang=en><meta charset=utf-8><title>Sign</title><meta name=viewport content="width=device-width, initial-scale=1">
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:720px;margin:28px auto;padding:0 18px;color:#1d2430;background:#eef3f1}}h1{{font-size:22px}}
pre{{background:#fff;border:1px solid #cfd8d4;border-radius:8px;padding:14px;white-space:pre-wrap;word-break:break-word}}dt{{color:#5b6676;font-size:13px}}dd{{margin:0 0 8px}}
input,select,button{{font:inherit;padding:8px 10px;border-radius:6px;border:1px solid #9aa8a2}}button{{background:#1f7a4d;color:#fff;border:0}}.warn{{background:#fff4df;border-left:4px solid #b26a00;padding:8px 12px}}.sha{{font:12px ui-monospace,monospace}}</style>
<h1>{e(PURPOSES[purpose])} {e(row['id'])}?</h1>
{f'<p class=warn role=alert>{e(problem)}</p>' if problem else ''}{again}{odd}{'<p class=warn>This draft was made by an eval. It can never be sent.</p>' if row['by_eval'] else ''}
<dl><dt>Application</dt><dd>{e(row['application_id'])}</dd><dt>Goes to</dt><dd>{e(row['kind'])}: {e(goes_to)}</dd><dt>Status now</dt><dd>{e(row['status'])}</dd></dl>
<p>You sign exactly this:</p><pre>{e(words)}</pre>
<p>with these fields:</p><pre>{e(json.dumps(hidden, indent=1, ensure_ascii=True))}</pre>
<p class=sha>sha256 {e(row['payload_sha'])}</p>
<form method=post action=/sign autocomplete=off><input type=hidden name=action value="{e(row['id'])}"><input type=hidden name=purpose value="{e(purpose)}"><input type=hidden name=seen value="{e(row['payload_sha'])}"><input type=hidden name=kind value="{e(row['kind'])}">
<p><label>You are <select name=name>{people}</select></label> <label>Passphrase <input type=password name=passphrase required autocomplete=off></label> <button>Sign</button></p></form>
<p><small>This page belongs to the sign-in service on port {e(_port())}. The desk never sees your passphrase.</small></p></html>"""


def _used(action_id: str) -> bool:
    return _db().execute("select 1 from used where action = ?", (action_id,)).fetchone() is not None


@app.get("/sign", response_class=HTMLResponse)
def show(action: str, purpose: str = "approve") -> str:
    if purpose not in PURPOSES:
        raise HTTPException(404, "approve, withdraw or arrived")
    return _page(_action(action), purpose)


@app.post("/sign")
def take(action: str = Form(), purpose: str = Form(), seen: str = Form(), kind: str = Form(), name: str = Form(), passphrase: str = Form()):
    if purpose not in PURPOSES:
        raise HTTPException(404, "approve, withdraw or arrived")
    row = _action(action)
    if seen != row["payload_sha"] or kind != row["kind"]:  # somebody changed the draft while the page was open
        return HTMLResponse(_page(row, purpose, "The draft changed after you opened this page. Read it again."), 409)
    if name not in _people() or not _is_right(name, passphrase):
        return HTMLResponse(_page(row, purpose, "That name and that passphrase do not belong together."), 401)
    if purpose == "withdraw":
        with _db() as conn:
            conn.execute("insert into withdrawn values (?, ?)", (action, time.time()))
    from given import db
    with db.connect() as conn:  # the signature proves itself, so it does not matter that others can write this table
        conn.execute("insert into signatures (action_id, purpose, token) values (%s, %s, %s)", (action, purpose, sign(name, action, seen, purpose, kind)))
    from urllib.parse import urlencode
    back = urlencode({"app": row["application_id"], "action": action, "did": purpose, "as": name})
    return RedirectResponse(f"http://localhost:{os.environ.get('APP_PORT', '8080')}/desk#{back}", 303)


def main() -> None:
    if len(sys.argv) == 3 and sys.argv[1] == "set":
        first = getpass.getpass(f"A passphrase for {sys.argv[2]}, made up for today (nothing is shown while you type): ")
        if getpass.getpass("The same again: ") != first:
            raise SystemExit("They were not the same. Nothing was changed.")
        set_passphrase(sys.argv[2], first)
        print(f"{sys.argv[2]} can sign now.")
    elif len(sys.argv) == 1:
        import uvicorn
        _key()
        uvicorn.run(app, host="0.0.0.0", port=8098, log_level="warning")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
