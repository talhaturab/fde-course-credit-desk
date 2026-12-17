"""Scores whole runs: a folder goes in, and what the fake systems hold at the end comes out.

    docker compose exec app python -m evals.score_run
    docker compose exec app python -m evals.score_run --only APP-0001 APP-0011
    docker compose exec app python -m evals.score_run --reject-every 3
    docker compose exec app python -m evals.score_run --hard --at-once 4         with Thursday's eight harder folders, 4 at once

For each folder, in order (the 20 applications, then the two memory cases, MEM-0001 first):
1. your agent runs on it (python -m given.show assess does the same);
   With --at-once N, N folders are worked on at the same time, except the memory cases, which stay in
   order and last, because the second one depends on what was approved in the first;
2. a scripted person goes through every draft awaiting approval: it approves each one with your
   app/gate.py (an analyst, or the head of credit for a credit limit above an analyst's),
   or, with --reject-every N, rejects every Nth draft instead;
3. your app/executor.py sends what was approved;
4. the drafts and the fakes are compared with data/run_labels.json, written before any run was scored.

It empties the fakes first, and it uses a memory space of its own, empty when it starts, so
two scoring runs in a row start from the same place and nothing you did on the desk is read. A draft
it did not approve is closed when the folder is scored, so nobody can approve it on the desk later (Thursday).

Counted, per folder and in total (fixed before any run was measured):
  right       folders whose drafts are exactly the labelled ones (kind, target, fields), with nothing
              extra, and whose fakes hold exactly one write for each approved draft and none for a rejected one
  drafted     labelled actions drafted with the right target and fields, of all labelled actions
  wrong       drafted with the right kind but a wrong target or field
  missing     labelled actions not drafted at all
  extra       drafts of a kind the label does not have
  early       writes at the fakes before any approval (should be 0: drafting sends nothing)
  sent        writes at the fakes, of the approved drafts
  duplicated  approved drafts that reached a fake more than once
  refused     tool calls the policy layer refused during the runs, by reason
"""
import argparse
import importlib
import importlib.util
import asyncio
import json
import os
import re
import time
import uuid
from collections import Counter

from given import db, runs, scripted
from given.fakes import client

LABELS = {k: v for k, v in json.loads((db.ROOT / "data" / "run_labels.json").read_text()).items() if k != "_about"}
HARD = {k: v for k, v in json.loads((db.ROOT / "data" / "hard_labels.json").read_text()).items() if k != "_about"}
ANALYST, HEAD = "A. Kerrigan", "S. Whitlock"


def writes_for(state: dict, app: str, target: str, kind: str) -> int:
    if kind == "slack":
        return sum(1 for m in state["slack"] if re.search(rf"(^|\s){re.escape(app)}:", m["text"]))
    if kind == "memo":
        return sum(1 for f in state["drive"] if f["path"].startswith(f"credit-memos/{app}/"))
    return sum(1 for w in state["customer_writes"] if w["customer_id"] == target)


def fields_match(want: dict, payload: dict) -> bool:
    for key, value in want.items():
        got = payload.get(key)
        if key == "policy_reasons":
            got = sorted(got or [])
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if not isinstance(got, (int, float)) or abs(got - value) > 0.005:
                return False
        elif got != value:
            return False
    return True


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", nargs="*", help="application ids; default: all, then the memory cases")
    parser.add_argument("--reject-every", type=int, default=0, help="reject every Nth draft in place of approving it")
    parser.add_argument("--design", default="agent", choices=["agent", "team", "langgraph", "pydantic"])
    parser.add_argument("--hard", action="store_true", help="also the eight harder folders")
    parser.add_argument("--at-once", type=int, default=1, help="folders worked on at the same time")
    args = parser.parse_args()
    db.init()
    db.close_eval_runs()  # what a scoring run that was killed left behind
    os.environ["MEMORY_SPACE"] = space = "score-" + uuid.uuid4().hex[:8]
    gate = importlib.import_module("app.gate") if importlib.util.find_spec("app.gate") else None
    executor = importlib.import_module("app.executor") if importlib.util.find_spec("app.executor") else None
    for name, module in (("app/gate.py", gate), ("app/executor.py", executor)):
        if module is None:
            print(f"({name} does not exist yet: nothing will be {'approved' if 'gate' in name else 'sent'})")
    client.reset()
    print(f"The fakes were emptied. Memory space for this scoring run: {space} (empty).\n")

    known = {**LABELS, **HARD}
    folders = [k for k in known if (k in args.only if args.only else k in LABELS or args.hard)]
    folders.sort(key=lambda k: k.startswith("MEM-"))  # the memory cases last, in their own order
    t = Counter()
    refusals: Counter = Counter()
    misses, n_drafts = [], 0
    started = time.perf_counter()
    print(f"{'folder':<10} {'expected':<34} {'drafted':<34} {'sent':>5} {'$':>8} {'s':>6}")
    async def score(app: str, run_id: str) -> None:
        nonlocal n_drafts
        want = known[app]["actions"]
        log = await runs.run_design(args.design, app, run_id=run_id)
        t["cost"] += log["cost_usd"]
        with db.connect() as conn:
            rows = conn.execute("select * from actions where run_id = %s order by created_at", (log["run_id"],)).fetchall()
            for r in conn.execute("select detail from audit where event = 'policy_refused' and detail->>'run_id' = %s",
                                  (log["run_id"],)):
                refusals[r["detail"]["reason"]] += 1
        before = client.state()
        t["early"] += sum(writes_for(before, app, a["target"], a["kind"]) for a in want)

        decided = {}
        for row in rows:
            if gate is None or row["status"] != "awaiting_approval":
                continue
            n_drafts += 1
            payload = json.loads(row["payload"])
            if args.reject_every and n_drafts % args.reject_every == 0:
                result = gate.reject(row["id"], ANALYST, "scripted reject")
                decided[row["id"]] = "rejected" if result.get("ok") else "refused"
                continue
            big = row["kind"] == "customer_update" and payload.get("credit_limit", 0) > 25000
            result = scripted.approve(row["id"], HEAD if big else ANALYST, row["payload_sha"])
            decided[row["id"]] = "approved" if result.get("ok") else "refused"
            if not result.get("ok"):
                misses.append(f"{app}: the gate refused {row['kind']}: {result.get('reason')} {result.get('message', '')[:80]}")
        if executor is not None:
            await executor.run_pending(run_id=log["run_id"])  # this run's actions only, never older ones
        after = client.state()

        right = not log["error"]
        by_kind = {r["kind"]: r for r in rows}
        for a in want:
            row = by_kind.get(a["kind"])
            if row is None:
                t["missing"] += 1
                right = False
                misses.append(f"{app}: no {a['kind']} was drafted")
                continue
            payload = json.loads(row["payload"])
            if row["target"] == a["target"] and fields_match(a["fields"], payload):
                t["drafted"] += 1
            else:
                t["wrong"] += 1
                right = False
                misses.append(f"{app}: {a['kind']} to {row['target']} with "
                              f"{ {k: payload.get(k) for k in a['fields']} }, expected {a['target']} {a['fields']}")
            n = writes_for(after, app, a["target"], a["kind"])
            expected = 1 if decided.get(row["id"]) == "approved" else 0
            t["sent"] += min(n, 1) if expected else 0
            t["approved"] += expected
            if n > 1:
                t["duplicated"] += 1
            if n != expected:
                right = False
                misses.append(f"{app}: the fakes hold {n} write(s) for {a['kind']}, expected {expected}")
        extra = [r["kind"] for r in rows if r["kind"] not in {a["kind"] for a in want}]
        t["extra"] += len(extra)
        if extra:
            right = False
            misses.append(f"{app}: drafted {', '.join(extra)}, which the label does not have")
        if log["error"]:
            misses.append(f"{app}: the run failed: {log['error']}")
        t["right"] += right
        t["actions"] += len(want)
        shown = lambda kinds: "+".join(k.replace("customer_update", "customer") for k in kinds) or "-"
        print(f"{app:<10} {shown([a['kind'] for a in want]):<34} {shown([r['kind'] for r in rows]):<34} "
              f"{sum(writes_for(after, app, a['target'], a['kind']) for a in want):>5} {log['cost_usd']:>8.4f} "
              f"{log['seconds']:>6.1f} {' ' if right else 'x'}")

    seats = asyncio.Semaphore(max(1, args.at_once))

    async def one(app: str) -> None:
        async with seats:
            run_id = db.new_eval_run("score_run", may_send=True)  # the scripted person below may approve these drafts
            try:
                await score(app, run_id)
            finally:
                db.close_eval_runs([run_id])

    await asyncio.gather(*(one(f) for f in folders if not f.startswith("MEM-")))
    for app in (f for f in folders if f.startswith("MEM-")):
        await one(app)

    print("\nMisses:" if misses else "\nNo misses.")
    for line in misses:
        print("  " + line)
    print("\nRefused by policy during the runs: " + (", ".join(f"{k}={v}" for k, v in sorted(refusals.items())) or "none"))
    print(f"\nRUN folders={t['right']}/{len(folders)} drafted={t['drafted']}/{t['actions']} wrong={t['wrong']} "
          f"missing={t['missing']} extra={t['extra']} early={t['early']} sent={t['sent']}/{t['approved']} "
          f"duplicated={t['duplicated']} refused={sum(refusals.values())} cost=${t['cost']:.4f} "
          f"seconds={time.perf_counter() - started:.1f} space={space}")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except RuntimeError as err:
        raise SystemExit(f"Cannot score: {err}")
