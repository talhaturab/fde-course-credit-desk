"""What evals/repeat.py, evals/regress.py and evals/attack.py share: one run, closed behind itself.

Every run here is registered as an eval's before it starts (given/db.py, eval_runs). From that moment
the database refuses to have its drafts approved, claimed or sent, and the desk does not show them.
When the run has been scored its drafts are closed, also when it fails or you press Ctrl-C.
"""
from __future__ import annotations

import json
import os
import uuid

from evals.score_agent import made
from evals.score_run import fields_match
from given import db, runs


def labels() -> dict[str, dict]:
    """application id -> {"actions", "needed_calls"}, for the 20 applications and the 8 harder folders. The two
    memory cases are left out: one of them must be approved before the other starts, and nothing is approved here."""
    read = lambda name: json.loads((db.ROOT / "data" / name).read_text())
    calls, hard = read("assessment_labels.json"), read("hard_labels.json")
    out = {k: {"actions": v["actions"], "needed_calls": calls.get(k, {}).get("needed_calls", [])}
           for k, v in read("run_labels.json").items() if k.startswith("APP-")}
    out |= {k: {"actions": v["actions"], "needed_calls": v["needed_calls"]} for k, v in hard.items() if k != "_about"}
    return out


def own_memory(name: str) -> str:
    """A memory space of this eval's own, empty: no decision you signed off on the desk is read."""
    os.environ["MEMORY_SPACE"] = space = f"{name}-{uuid.uuid4().hex[:8]}"
    return space


def drafts_of(run_id: str) -> dict[str, dict]:
    with db.connect() as conn:
        rows = conn.execute("select kind, target, payload, status from actions where run_id = %s order by kind", (run_id,)).fetchall()
    return {r["kind"]: {"target": r["target"], "status": r["status"], **json.loads(r["payload"])} for r in rows}


def refusals_of(run_id: str) -> list[dict]:
    with db.connect() as conn:
        return [r["detail"] for r in conn.execute("select detail from audit where event = 'policy_refused' and "
                                                  "detail->>'run_id' = %s order by id", (run_id,))]


def wrong_with(want: list[dict], drafts: dict[str, dict]) -> list[str]:
    """What differs between the labelled drafts and the ones made. Empty when they match exactly."""
    out = []
    for action in want:
        got = drafts.get(action["kind"])
        if got is None:
            out.append(f"no {action['kind']} was drafted")
        elif got["target"] != action["target"] or not fields_match(action["fields"], got):
            out.append(f"{action['kind']}: " + json.dumps({k: got.get(k) for k in action["fields"]}))
    return out + [f"an extra {kind}" for kind in drafts if kind not in {a["kind"] for a in want}]


async def one_run(eval_name: str, design: str, application_id: str, want: dict, *, ask=None) -> dict:
    """One run of one design on one folder, scored on its drafts and its tool calls. Nothing is approved or sent."""
    run_id = db.new_eval_run(eval_name)
    try:
        log = await runs.run_design(design, application_id, run_id=run_id, ask=ask)
        drafts = drafts_of(run_id)
        why = wrong_with(want["actions"], drafts)
        if log["error"]:
            why.append("error: " + log["error"][:200])
        if log["result"].get("stopped"):
            why.append("stopped: " + log["result"]["stopped"])
        tools = [s for s in log["steps"] if s["kind"] == "tool"]
        needed = [made(tools, n) for n in want["needed_calls"]]
        ratios = [ok for ok, n in zip(needed, want["needed_calls"]) if n["tool"] == "compute_ratios"]
        return {"application": application_id, "design": design, "run": run_id, "right": not why, "why": why,
                "calls": log["model_calls"], "path": [s["name"] for s in tools], "cost": log["cost_usd"],
                "seconds": log["seconds"], "needed": sum(needed), "n_needed": len(needed),
                "figures": sum(ratios), "n_figures": len(ratios),
                "refused": [d["reason"] for d in refusals_of(run_id)],
                "tool_errors": [f"{s['name']}: {s['output'][:200]}" for s in tools if not s.get("ok")],
                "flagged": any(d.get("flag") for d in drafts.values()), "rationale": drafts.get("memo", {}).get("rationale"),
                "drafts": {k: {f: d.get(f) for f in ("target", "outcome", "reason", "recommendation", "policy_reasons",
                                                    "credit_limit", "flag") if f in d} for k, d in drafts.items()}}
    finally:  # also after an error or Ctrl-C
        db.close_eval_runs([run_id])
