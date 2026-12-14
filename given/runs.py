"""The run log: what a design did for one application, step by step.

Every model call made through given.llm while a run is open is written down as a
step. Your own code adds a step with note(). When the run ends, the log is saved
to the database and to runs/<run_id>.json, and the reviewer's desk shows it.
"""
from __future__ import annotations

import importlib
import json
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

from given import db

OUTCOMES = ("proceed", "send_back", "escalate", "refuse")
DOC_TYPES = ("application_form", "balance_sheet", "income_statement", "tax_return", "trade_reference", "other")
DESIGNS = {
    "one_call": "given.designs.one_call",
    "agent_loop": "given.designs.agent_loop",
    "workflow": "app.triage.workflow",
}
_current: ContextVar[dict | None] = ContextVar("run", default=None)


def _clip(value, limit: int = 600) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text if len(text) <= limit else text[:limit] + " ..."


def add_step(kind: str, name: str, *, target: str = "", input="", output="", **extra) -> None:
    """Adds one step to the open run. Does nothing when no run is open (as in a unit test)."""
    run = _current.get()
    if run is None:
        return
    run["steps"].append({"n": len(run["steps"]) + 1, "kind": kind, "name": name, "target": target,
                         "at_seconds": round(time.perf_counter() - run["_t0"], 2),
                         "input": _clip(input), "output": _clip(output), **extra})


def note(name: str, output, *, target: str = "", kind: str = "check") -> None:
    """Call this from your own code to record a step that is not a model call.

    note("complete_set", {"missing": ["tax_return"]})
    """
    add_step(kind, name, target=target, output=output)


async def run_design(design: str, application_id: str) -> dict:
    """Runs one design on one application, records every step, saves the log and returns it."""
    if design not in DESIGNS:
        raise ValueError(f"Unknown design {design!r}. Known: {', '.join(DESIGNS)}")
    if not db.documents(application_id):
        raise LookupError(f"No application {application_id!r}")
    try:
        module = importlib.import_module(DESIGNS[design])
    except ModuleNotFoundError as err:
        if design == "workflow":
            raise RuntimeError("app/triage/workflow.py does not exist yet. You write it in the step "
                               "\"Triage 2\"; it must define: async def triage(application_id)") from err
        raise
    if not hasattr(module, "triage"):
        raise RuntimeError(f"{DESIGNS[design].replace('.', '/')}.py must define: async def triage(application_id)")

    run = {"run_id": "r_" + uuid.uuid4().hex[:10], "design": design, "application_id": application_id,
           "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "steps": [],
           "_t0": time.perf_counter()}
    token = _current.set(run)
    try:
        result = await module.triage(application_id)
        error = None
    except Exception as err:  # the run is still saved, so a failure can be read afterwards
        result, error = {}, f"{type(err).__name__}: {err}"
    finally:
        _current.reset(token)

    models: dict[str, int] = {}
    for step in run["steps"]:
        if step["kind"] == "model":
            models[step["model"]] = models.get(step["model"], 0) + 1
    log = {
        "run_id": run["run_id"], "design": design, "application_id": application_id,
        "started_at": run["started_at"],
        "seconds": round(time.perf_counter() - run["_t0"], 2),
        "cost_usd": round(sum(s.get("cost_usd", 0) for s in run["steps"]), 6),
        "model_calls": sum(models.values()),
        "fallback_calls": sum(1 for s in run["steps"] if s.get("fell_back")),
        "models": models,
        "result": {"outcome": result.get("outcome"), "reason": result.get("reason"),
                   "documents": result.get("documents", [])},
        "error": error,
        "steps": run["steps"],
    }
    db.save_run(log)
    folder = Path(db.ROOT / "runs")
    folder.mkdir(exist_ok=True)
    (folder / f"{log['run_id']}.json").write_text(json.dumps(log, indent=2))
    return log
