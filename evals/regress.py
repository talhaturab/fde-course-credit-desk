"""Did today's change break what worked yesterday?

    docker compose exec app python -m evals.regress                       your tests, then every recording. No model call
    docker compose exec app python -m evals.regress --live                the same, then three folders with the real model
    docker compose exec app python -m evals.regress add r_1a2b3c my-case  records one of your runs as a new case

A recording is evals/replays/<name>.json: the model's replies in one run, what the tools answered, and the
drafts that came out. Playing it back needs app/replay.py, which you write. The replies come from the file;
your tools, your policy and your drafts run live.

OLD beside a case: the prompt, the tools' forms or the model in .env are not what they were when it was
recorded. The case still tests your code. It no longer says what the model would do: only --live does.

It empties the fakes first, so that a customer's old limit is the one the recording saw. The drafts of a
playback are an eval's: they cannot be approved or sent.
"""
import argparse
import asyncio
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

from evals import harness
from given import db, llm, runs
from given.fakes import client

HOME = Path(db.ROOT) / "evals" / "replays"
FIELDS = {"slack": ("outcome", "reason", "recommendation", "policy_reasons", "flag"), "memo": ("recommendation", "policy_reasons", "flag"),
          "customer_update": ("credit_limit", "flag")}
LIVE = ["APP-0001", "APP-0009", "HARD-0002"]


def drafted(run_id: str) -> list[dict]:
    """The part of each draft that must not change: where it goes and what it decides, not its wording."""
    return [{"kind": kind, "target": d["target"], **{f: d.get(f) for f in FIELDS[kind]}} for kind, d in harness.drafts_of(run_id).items()]


async def asked() -> str:
    """A short fingerprint of what the model is shown before it says anything: the prompt and the tools' forms."""
    from app.agent import loop, mcp_tools
    from app.agent.tools import REGISTRY
    async with mcp_tools.connected(REGISTRY) as live:
        return hashlib.sha256((loop.SYSTEM + json.dumps(live.schemas(), sort_keys=True)).encode()).hexdigest()[:12]


def reply_of(message: dict) -> dict:
    """An assistant message cut to what the loop uses. The provider's other fields are not kept."""
    out = {"role": "assistant", "content": message.get("content") or ""}
    if message.get("tool_calls"):
        out["tool_calls"] = [{"id": c["id"], "type": "function", "function": {"name": c["function"]["name"],
                              "arguments": c["function"]["arguments"]}} for c in message["tool_calls"]]
    return out


def unfold(messages: list[dict], calls: list[dict]) -> dict[str, str]:
    """Tool call id -> what the tool answered. The loop cuts old results down in the conversation; the full ones
    are in the run's list of calls, in the same order."""
    asked = {c["id"]: c["function"] for m in messages if m["role"] == "assistant" for c in m.get("tool_calls") or []}
    out, left = {}, list(calls)
    for m in (m for m in messages if m["role"] == "tool"):
        answer, name = json.loads(m["content"]), asked[m["tool_call_id"]]["name"]
        worked = next((c for c in left if c["name"] == name), None) if answer["ok"] else None
        if worked:
            left.remove(worked)
        out[m["tool_call_id"]] = json.dumps({"ok": True, "result": worked["result"]}, ensure_ascii=False) if worked and answer.get("folded") else m["content"]
    return out


def add(run_id: str, name: str) -> None:
    if not re.fullmatch(r"[\w-]{1,60}", name):
        raise SystemExit("A case's name is letters, digits, - and _.")
    saved = db.load_state(run_id)
    if saved is None:
        raise SystemExit(f"There is no saved run {run_id}. `python -m given.show actions` and the desk show run ids.")
    if saved["facts"].get("design", "agent") != "agent" or not saved["messages"]:
        raise SystemExit("Only a run of your single agent (app/agent/loop.py) can be recorded: the loop saves its replies.")
    messages = saved["messages"]
    with db.connect() as conn:
        row = conn.execute("select log->>'error' as error from runs where id = %s", (run_id,)).fetchone()
    error = (row or {}).get("error") or ""
    case = {"application_id": saved["application_id"], "asked": asyncio.run(asked()), "model": llm.FALLBACK,
            "replies": [reply_of(m) for m in messages if m["role"] == "assistant"],
            "results": unfold(messages, saved["facts"].get("calls") or []),
            "expect": drafted(run_id), "error": error}
    kind, _, text = error.partition(": ")
    if kind in ("LLMError", "OverDailyLimit"):  # the model call itself failed: it is part of the recording
        case["replies"].append({"raise": kind, "text": text})
    HOME.mkdir(exist_ok=True)
    (HOME / f"{name}.json").write_text(json.dumps(case, indent=1, ensure_ascii=False))
    print(f"evals/replays/{name}.json: {len(case['replies'])} replies, {len(case['expect'])} drafts. It is now part of evals.regress.")


async def play() -> int:
    try:
        from app import replay
    except ImportError as err:
        raise SystemExit(f"app/replay.py is not ready yet ({err}). You write it in the step \"Play a run back\".")
    harness.own_memory("replay")
    client.reset()
    print("\nRecordings (the fakes were emptied; no model is called):")
    now, failed = await asked(), 0
    for path in sorted(HOME.glob("*.json")):
        case = json.loads(path.read_text())
        missing = {"application_id", "asked", "model", "replies", "results", "expect"} - case.keys()
        if missing or not db.documents(case["application_id"]):
            failed += 1
            print(f"  FAIL {path.stem:<24} not a recording: {', '.join(sorted(missing)) or 'there is no folder ' + case['application_id']}")
            continue
        tape, run_id = replay.Tape(case), db.new_eval_run("regress")
        try:
            log = await runs.run_design("agent", case["application_id"], run_id=run_id, ask=tape.ask)
            ended = log["error"] or (f"stopped: {log['result']['stopped']}" if log["result"].get("stopped") else None)
            why = replay.differences(case, tape, drafted(run_id), ended)
        finally:
            db.close_eval_runs([run_id])
        changed = [w for w, then, today in (("prompt or tool forms", case["asked"], now), ("model", case["model"], llm.FALLBACK)) if then != today]
        failed += bool(why)
        print(f"  {'FAIL' if why else 'ok  '} {path.stem:<24} {len(case['replies']):>2} replies" + (f"  OLD ({' and '.join(changed)} changed)" if changed else ""))
        for line in why:
            print(f"       {line}")
    return failed


async def live() -> int:
    """Three folders with the real model, and a check that the model which answered is the one in .env."""
    harness.own_memory("live")
    labels, failed = harness.labels(), 0
    print(f"\nLive, with {llm.FALLBACK}:")
    for folder in LIVE:
        row = await harness.one_run("live", "agent", folder, labels[folder])
        with db.connect() as conn:
            steps = conn.execute("select log->'steps' as steps from runs where id = %s", (row["run"],)).fetchone()["steps"]
        answered = sorted({s.get("answered_by") or "unknown" for s in steps if s["kind"] == "model"})
        other = [a for a in answered if a != llm.FALLBACK]
        bad = not row["right"] or bool(other)
        failed += bad
        print(f"  {'FAIL' if bad else 'ok  '} {folder}  {row['calls']} calls, ${row['cost']:.4f}, {row['seconds']:.0f} s, answered by {', '.join(answered)}")
        for line in row["why"] + ([f"the model in .env did not answer: {', '.join(other)} did"] if other else []):
            print(f"       {line}")
    return failed


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("what", nargs="*", help="nothing, or: add RUN_ID NAME")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--no-tests", action="store_true", help="only the recordings")
    args = parser.parse_args()
    db.init()
    db.close_eval_runs()
    if args.what:
        if len(args.what) != 3 or args.what[0] != "add":
            raise SystemExit("Use: python -m evals.regress add RUN_ID NAME")
        return add(*args.what[1:])
    tests = 0 if args.no_tests else subprocess.run([sys.executable, "-m", "pytest", "-q", "tests"]).returncode
    played = asyncio.run(play())
    lived = asyncio.run(live()) if args.live else 0
    print(f"\nREGRESS tests={'skipped' if args.no_tests else 'failed' if tests else 'passed'} recordings_failed={played}"
          + (f" live_failed={lived}" if args.live else ""))
    sys.exit(1 if tests or played or lived else 0)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as err:
        raise SystemExit(f"Cannot run: {err}")
