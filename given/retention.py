"""Personal data: where it lies, and how long it may stay. Given: do not edit, except KEEP_DAYS.

    docker compose exec app python -m given.show where "J. Tarrowell"      in which stores a name lies
    docker compose exec app python -m given.retention                      what is past its time (it deletes nothing)
    docker compose exec app python -m given.retention --purge              and deletes it

The periods are made up. At a client they are the client's decision, with its lawyer: how long each store is needed, and for what.
"""
import json
import sys
import time
from pathlib import Path

from given import db

KEEP_DAYS = {"run_state": 30, "runs": 90, "runs/*.json": 90, "memory": 730}  # the audit log is not here: it is kept, and holds no documents
STORES = {  # store: (query for rows holding the words, what it is for)
    "documents": ("select count(*) as n from documents where body like %s", "the folder itself"),
    "run_state": ("select count(*) as n from run_state where messages::text like %s or facts::text like %s", "to carry on a killed run: holds whole documents"),
    "runs": ("select count(*) as n from runs where log::text like %s", "the run log the desk shows"),
    "actions": ("select count(*) as n from actions where payload like %s", "what a person approved, word for word"),
    "memory": ("select count(*) as n from memory where array_to_string(directors, ',') like %s", "to notice an earlier decline"),
    "audit": ("select count(*) as n from audit where detail::text like %s or actor like %s", "who decided what, and when"),
}


def show_where(words: str) -> None:
    total = 0
    with db.connect() as conn:
        for store, (query, why) in STORES.items():
            n = conn.execute(query, (f"%{words}%",) * query.count("%s")).fetchone()["n"]
            total += n > 0
            print(f"  {store:<12} {n:>5} rows   {why}")
    files = sum(words in p.read_text() for p in (db.ROOT / "runs").glob("*.json"))
    print(f"  {'runs/*.json':<12} {files:>5} files  the same log, as a file on your laptop")
    slack = 0
    with db.connect() as conn:
        slack = conn.execute("select count(*) as n from actions where kind = 'slack' and status = 'sent' and payload::json->>'text' like %s", (f"%{words}%",)).fetchone()["n"]
    print(f"  {'Slack':<12} {slack:>5} messages sent with it")
    print(f"WHERE stores={total + (files > 0) + (slack > 0)} slack={slack}")


def old(conn) -> dict[str, list]:
    ids = lambda q, days: [r["id"] for r in conn.execute(q, (days,))]
    return {"run_state": ids("select run_id as id from run_state where status not in ('running', 'paused') and updated_at < now() - make_interval(days => %s)", KEEP_DAYS["run_state"]),
            "runs": ids("select id from runs where at < now() - make_interval(days => %s)", KEEP_DAYS["runs"]),
            "memory": ids("select space || '/' || application_id as id from memory where at < now() - make_interval(days => %s)", KEEP_DAYS["memory"])}


def main() -> None:
    db.init()
    purge = "--purge" in sys.argv[1:]
    with db.connect() as conn:
        found = old(conn)
        files = [p for p in Path(db.ROOT / "runs").glob("*.json") if p.stat().st_mtime < time.time() - KEEP_DAYS["runs/*.json"] * 86400]
        if purge:
            conn.execute("delete from run_state where run_id = any(%s)", (found["run_state"],))
            conn.execute("delete from runs where id = any(%s)", (found["runs"],))
            conn.execute("delete from memory where space || '/' || application_id = any(%s)", (found["memory"],))
            for p in files:
                p.unlink()
            conn.execute("insert into audit (actor, event, subject, detail) values ('retention', 'purged', '', %s)",  # that it was done, not what was in it
                         (json.dumps({k: len(v) for k, v in found.items()} | {"files": len(files)}),))
    for store, rows in found.items():
        print(f"  {store:<12} older than {KEEP_DAYS[store]} days: {len(rows)}")
    print(f"RETENTION run_state={len(found['run_state'])} runs={len(found['runs'])} memory={len(found['memory'])} files={len(files)} {'deleted' if purge else 'nothing deleted'}")


if __name__ == "__main__":
    main()
