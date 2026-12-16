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
    # Tuesday
    "agent": "app.agent.loop",                       # yours: async def assess(application_id)
    "workflow_given": "given.monday.triage.workflow",  # Monday's finished triage, for a student whose own is not working
    # Thursday
    "team": "app.agent.team",                        # yours: a supervisor, a reader and a checker
    "langgraph": "given.ports.langgraph_agent",      # the single agent on LangGraph
    "pydantic": "given.ports.pydantic_agent",        # the single agent on Pydantic AI
}
ENTRY = {"agent": "assess", "team": "assess", "langgraph": "assess", "pydantic": "assess"}  # the function a design must define; triage for the others
_current: ContextVar[dict | None] = ContextVar("run", default=None)


def _clip(value, limit: int = 600) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text if len(text) <= limit else text[:limit] + " ..."


def steps() -> list[dict]:
    """The open run's steps so far, as plain JSON. A loop saves them with its state (Wednesday),
    so a resumed run's log still shows what happened before the kill."""
    run = _current.get()
    return json.loads(json.dumps(run["steps"], default=str)) if run else []


def current_id() -> str:
    """The open run's id, or "" when no run is open."""
    run = _current.get()
    return run["run_id"] if run else ""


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


def _plain(value):
    """A number that is not finite (NaN, Infinity) is not JSON, and the database refuses it."""
    if isinstance(value, float) and value != value or value in (float("inf"), float("-inf")):
        return None
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def _causes(err: BaseException) -> list[BaseException]:
    """The errors inside an ExceptionGroup. An MCP connection wraps whatever fails while it is open,
    a model call included, in a group whose own message says nothing (Wednesday)."""
    if isinstance(err, BaseExceptionGroup):
        return [cause for inner in err.exceptions for cause in _causes(inner)]
    return [err]


async def run_design(design: str, application_id: str, *, run_id: str = "", earlier_steps: list | None = None,
                     ask=None) -> dict:
    """Runs one design on one application, records every step, saves the log and returns it.

    run_id and earlier_steps are for resuming a run that was killed (Wednesday): the run keeps
    its id, and its log starts with the steps saved before the kill. ask stands in for llm.ask when a
    recorded run is played back (Thursday)."""
    if design not in DESIGNS:
        raise ValueError(f"Unknown design {design!r}. Known: {', '.join(DESIGNS)}")
    if not db.documents(application_id):
        raise LookupError(f"No application {application_id!r}")
    entry = ENTRY.get(design, "triage")
    try:
        module = importlib.import_module(DESIGNS[design])
    except ModuleNotFoundError as err:
        if design == "workflow":
            raise RuntimeError("app/triage/workflow.py does not exist yet. You write it in the step "
                               "\"Triage 2\"; it must define: async def triage(application_id). "
                               "Monday's finished one is the design workflow_given.") from err
        if design == "agent" and err.name in ("app", "app.agent", "app.agent.loop"):
            raise RuntimeError("app/agent/loop.py does not exist yet. You write it on Tuesday; "
                               "it must define: async def assess(application_id)") from err
        if design == "team" and err.name == "app.agent.team":
            raise RuntimeError("app/agent/team.py does not exist yet. You write it on Thursday; "
                               "it must define: async def assess(application_id)") from err
        if design == "agent" and (err.name or "").startswith("app."):
            raise RuntimeError(f"app/agent/loop.py imports {err.name}, and that file does not exist yet.") from err
        raise
    if not hasattr(module, entry):
        raise RuntimeError(f"{DESIGNS[design].replace('.', '/')}.py must define: async def {entry}(application_id)")

    run = {"run_id": run_id or "r_" + uuid.uuid4().hex[:10], "design": design, "application_id": application_id,
           "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "steps": list(earlier_steps or []),
           "_t0": time.perf_counter()}
    token = _current.set(run)
    try:
        result = await getattr(module, entry)(application_id, **({"ask": ask} if ask else {}))
        error = None
        if hasattr(result, "model_dump"):  # a Pydantic model is taken as its fields
            result = result.model_dump(mode="json")
        if not isinstance(result, dict):
            result, error = {}, f"{entry} returned {type(result).__name__}, not a dict"
    except Exception as err:  # the run is still saved, so a failure can be read afterwards
        result, error = {}, "; ".join(f"{type(e).__name__}: {e}" for e in _causes(err))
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
                   "documents": result.get("documents") or [],
                   # Tuesday's agent adds these; they are absent from Monday's designs
                   **{k: result[k] for k in ("recommendation", "policy_reasons", "ratios", "stopped") if k in result}},
        "error": error,
        "steps": run["steps"],
    }
    log = _plain(json.loads(json.dumps(log, default=str)))  # plain JSON, whatever a tool was handed
    db.save_run(log)
    folder = Path(db.ROOT / "runs")
    folder.mkdir(exist_ok=True)
    (folder / f"{log['run_id']}.json").write_text(json.dumps(log, indent=2))
    return log
