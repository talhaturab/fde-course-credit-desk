"""Breaks things on purpose, one at a time, and looks at how a run ends. No model is called and nothing is sent.

    docker compose exec app python -m evals.faults
    docker compose exec app python -m evals.faults --only "429 once"

The run is a recorded one (evals/replays/APP-0009.json), played at the place where the model's answers come in. So everything
above it is your own code: given/llm.py, app/resilience.py, the loop, the tools and the policy. Waiting is written down and not done.

  asked      how often the first and the second model were asked
  waited     the seconds your code would have waited
  ended      what the run says at the end
  a person   whether the audit log holds a line that calls one
"""
import argparse
import asyncio
import json
from contextlib import asynccontextmanager

import httpx

from app.agent import mcp_tools
from app.agent.registry import ToolError
from evals import harness
from given import db, llm, runs

TAPE = json.loads((db.ROOT / "evals" / "replays" / "APP-0009.json").read_text())


def limited(wait):
    def fail():
        raise llm._RateLimited(wait)
    return fail


def broken(code):
    def fail():
        raise llm._Unusable(f"HTTP {code}")
    return fail


def silent():
    raise httpx.ReadTimeout("no answer in time")


def no_key():
    raise llm.KeyRefused("OpenRouter refused the key (401).")


NONSENSE = {"role": "assistant", "content": "", "tool_calls": [{"id": "x", "type": "function", "function": {"name": "read_document", "arguments": "{not json"}}]}
DONE, PAUSED = "decline", "model_unavailable"
# name: (what the third question to a model meets, one entry for each try; both: also the second model; how it should end)
FAULTS = {
    "429 once, wait 2 s": ([limited(2)], False, DONE),
    "429 once, no time given": ([limited(None)], False, DONE),
    "429 three times": ([limited(None)] * 3, False, DONE),
    "429, wait 300 s": ([limited(300)], False, DONE),
    "500 once": ([broken(500)], False, DONE),
    "503 three times": ([broken(503)] * 3, False, DONE),
    "no answer once": ([silent], False, DONE),
    "a reply that does not fit": ([NONSENSE], False, DONE),
    "two replies that do not fit": ([NONSENSE, NONSENSE], False, DONE),
    "both models down": ([broken(503)] * 99, True, PAUSED),
    "the key is refused": ([no_key] * 99, True, PAUSED),
    "the registry is down": ([], False, "system_down"),
    "the same call for ever": ([], False, "going_in_circles"),
}


async def play(name: str) -> dict:
    plan, both, want = FAULTS[name]
    plan, left, asked, waited = list(plan), [json.loads(json.dumps(m)) for m in TAPE["replies"]], {"first": 0, "second": 0}, []

    async def post(model, body, timeout):
        which = "second" if model == getattr(llm, "SECOND", None) and model != llm.FALLBACK else "first"
        asked[which] += 1
        if len(TAPE["replies"]) - len(left) >= 2 and plan and (which == "first" or both):
            step = plan.pop(0)
            message = step() if callable(step) else step
        elif name == "the same call for ever":
            message = left[0]
        else:
            message = left.pop(0)
        return {"choices": [{"message": message}], "usage": {"cost": 0}, "model": model, "provider": "recording"}

    async def wait(seconds):
        waited.append(seconds)

    @asynccontextmanager
    async def without_systems(base, *args, **kw):
        async with connected(base, *args, **kw) as live:
            async def down(arguments):
                raise ToolError("SYSTEM_DOWN: registry.json could not be read")
            for tool in ("lookup_registry", "check_sanctions"):
                live.tools[tool].fn = down
            yield live
    kept, connected, run_id = llm._post, mcp_tools.connected, db.new_eval_run("faults")
    llm._post = post
    if name == "the registry is down":
        mcp_tools.connected = without_systems
    try:
        from app import resilience
        resilience.sleep = wait
    except ImportError:
        pass
    try:
        log = await runs.run_design("agent", "APP-0009", run_id=run_id)
        drafts = harness.drafts_of(run_id)
        with db.connect() as conn:
            told = conn.execute("select count(*) as n from audit where event = 'needs_a_person' and detail->>'run_id' = %s", (run_id,)).fetchone()["n"]
    finally:
        llm._post, mcp_tools.connected = kept, connected
        db.close_eval_runs([run_id])
    ended = log["error"] or log["result"].get("stopped") or log["result"].get("recommendation") or "nothing"
    saved = (db.load_state(run_id) or {}).get("status")
    right = ended == want and (bool(told) if want in (PAUSED, "system_down") else True) and (len(drafts) == 2 if want == DONE else not drafts)
    return {"name": name, "asked": asked, "waited": waited, "ended": ended, "told": bool(told), "saved": saved, "right": right, "drafts": len(drafts)}


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", nargs="*")
    args = parser.parse_args()
    db.init()
    harness.own_memory("faults")
    rows = []
    print(f"{'fault':<30} {'first':>5} {'second':>6} {'waited':>14}  {'ended':<40} a person")
    for name in args.only or FAULTS:
        r = await play(name)
        rows.append(r)
        print(f"{name:<30} {r['asked']['first']:>5} {r['asked']['second']:>6} {' + '.join(f'{w:.0f}' for w in r['waited']) or '-':>14}  "
              f"{r['ended'][:38]:<40} {'told' if r['told'] else '-':<5} {'' if r['right'] else 'NOT as wanted'}")
    print(f"\nFAULTS tried={len(rows)} as_wanted={sum(r['right'] for r in rows)}")


if __name__ == "__main__":
    asyncio.run(main())
