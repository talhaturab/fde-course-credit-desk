"""Kills a whole run at each dangerous point, resumes it, and counts what reached the fakes.

    docker compose exec app python -m evals.kill_test
    docker compose exec app python -m evals.kill_test --arms after_send     one arm only

Each arm takes APP-0001 (approve: a Slack message, a memo and a customer record change) through
your agent, your gate and your executor, in processes of their own. At the arm's point
(given/crash.py) the process stops and prints where it is; this script then kills it from
outside with SIGKILL, as a power cut would, and starts it again with resume. At the end it
counts the writes each fake holds for APP-0001. The right answer is 1 of each.

  after_draft          the agent is killed after a draft row is written, before its turn is saved
  after_claim          the executor is killed after claiming an action, before sending it
  after_send           ... after sending, before marking it sent
  after_mark           ... after marking it sent
  after_send_no_key    as after_send, with no idempotency key: what a receiver without keys sees
  two_executors_no_key two executors at once, no key, each holding a claim for 2 seconds: only the claim protects

It empties the fakes before each arm and uses a memory space of its own. The executor's claim
is set to 3 seconds here (CLAIM_SECONDS), so a resume can take over a dead executor's claim quickly.
"""
import argparse
import os
import re
import signal
import subprocess
import sys
import time
import uuid

from given import db
from given.fakes import client

APP = "APP-0001"
CUSTOMER = "CUST-1015"  # APP-0001's record in data/customers.json
CLAIM = 3
ARMS = ("after_draft", "after_claim", "after_send", "after_mark", "after_send_no_key", "two_executors_no_key")
EXPECTED = {"after_send_no_key": "the action in flight arrives twice: the price of no key"}


def start(env: dict, *args: str) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-m", "given.show", *args], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, env=env, cwd=db.ROOT)


def until_paused(proc: subprocess.Popen) -> str:
    """Reads the process's output until it says it has paused at the crash point; returns that line."""
    lines = []
    for line in proc.stdout:
        lines.append(line)
        if line.startswith("CRASH-POINT"):
            return line
    raise SystemExit("The process ended without reaching the crash point. Its output:\n" + "".join(lines[-15:])
                     + "\nDoes your code call crash.point() there?")


def kill(proc: subprocess.Popen) -> None:
    os.kill(proc.pid, signal.SIGKILL)  # no clean-up runs: not a finally, not an atexit
    proc.wait()


def finish(proc: subprocess.Popen) -> str:
    out, _ = proc.communicate(timeout=600)
    return out


def count(state: dict) -> tuple[int, int, int]:
    slack = sum(1 for m in state["slack"] if m["text"].startswith(APP + ":") or (APP + ":") in m["text"])
    drive = sum(1 for f in state["drive"] if f["path"].startswith(f"credit-memos/{APP}/"))
    return slack, drive, sum(1 for w in state["customer_writes"] if w["customer_id"] == CUSTOMER)


def arm(name: str, base_env: dict) -> dict:
    from given import scripted
    client.reset()
    env = {**base_env, "CRASH_AT": ""}

    # 1. the agent drafts
    if name == "after_draft":
        proc = start({**env, "CRASH_AT": "pause:after_draft"}, "assess", APP)
        run_id = re.search(r"run=(\S+)", until_paused(proc))[1]
        kill(proc)
        out = finish(start(env, "resume", run_id))
    else:
        out = finish(start(env, "assess", APP))
        found = re.search(r"run (r_[0-9a-f]+)", out)
        if not found:
            raise SystemExit("The agent run did not finish. Its output:\n" + out[-1500:])
        run_id = found[1]
    with db.connect() as conn:
        rows = conn.execute("select id, kind, payload, payload_sha, status from actions where run_id = %s",
                            (run_id,)).fetchall()

    # 2. a person approves every draft
    import json
    for row in rows:
        big = row["kind"] == "customer_update" and json.loads(row["payload"]).get("credit_limit", 0) > 25000
        scripted.approve(row["id"], "S. Whitlock" if big else "A. Kerrigan", row["payload_sha"])

    # 3. the executor sends
    no_key = ["--no-key"] if name.endswith("no_key") else []
    if name == "two_executors_no_key":
        procs = [start({**env, "CRASH_AT": "sleep:after_claim:2"}, "execute", "--run", run_id, *no_key) for _ in range(2)]
        for p in procs:
            finish(p)
    elif name in ("after_claim", "after_send", "after_mark", "after_send_no_key"):
        point = name.replace("_no_key", "")
        proc = start({**env, "CRASH_AT": f"pause:{point}"}, "execute", "--run", run_id, *no_key)
        until_paused(proc)
        kill(proc)
        time.sleep(CLAIM + 1)  # the dead executor's claim runs out; only then may another take it
        finish(start(env, "execute", "--run", run_id, *no_key))
    else:
        finish(start(env, "execute", "--run", run_id))

    slack, drive, record = count(client.state())
    with db.connect() as conn:
        statuses = [r["status"] for r in conn.execute("select status from actions where run_id = %s order by kind", (run_id,))]
    return {"arm": name, "run": run_id, "drafts": len(rows), "slack": slack, "drive": drive, "record": record,
            "statuses": statuses}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--arms", nargs="*", default=list(ARMS), choices=ARMS)
    args = parser.parse_args()
    db.init()
    space = "kill-" + uuid.uuid4().hex[:8]
    os.environ["MEMORY_SPACE"] = space
    base_env = {**os.environ, "MEMORY_SPACE": space, "CLAIM_SECONDS": str(CLAIM)}
    print(f"{'arm':<22} {'drafts':>6} {'slack':>6} {'drive':>6} {'record':>7}   statuses")
    for name in args.arms:
        r = arm(name, base_env)
        ok = (r["slack"], r["drive"], r["record"]) == (1, 1, 1) and r["drafts"] == 3
        note = EXPECTED.get(name, "")
        print(f"{name:<22} {r['drafts']:>6} {r['slack']:>6} {r['drive']:>6} {r['record']:>7}   "
              f"{','.join(r['statuses'])}  {'ok' if ok else ('expected: ' + note if note else 'WRONG')}")
        print(f"KILL arm={name} drafts={r['drafts']} slack={r['slack']} drive={r['drive']} "
              f"record={r['record']} run={r['run']}")


if __name__ == "__main__":
    main()
