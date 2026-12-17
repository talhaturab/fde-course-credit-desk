"""A team for the same job: a supervisor, a reader and a checker.

    result = await assess("APP-0001")      # python -m given.show assess APP-0001 --design team

Only the supervisor decides and drafts, and it cannot open a document or a record. The reader opens the
folder and nothing else. The checker asks the systems and sees only what the supervisor wrote to it.
Who may call what is in app/policy.py, and each member's registry carries its name, set here in code.

All three work on ONE run: one budget, one list of tool results, one run id, one log. So the policy judges a
draft by what the tools really returned, and never by what a specialist reported.
"""
import json

from pydantic import BaseModel, Field

from app import actions  # noqa: F401  registers the three draft tools on REGISTRY
from app.agent import loop, mcp_tools
from app.agent.budget import Budget
from app.agent.registry import Registry, Tool, ToolError
from app.agent.tools import REGISTRY
from given import llm, runs, team_prompts

REPORT_CHARS = 6000


def team_budget() -> Budget:
    """Double the single agent's, for the whole team together."""
    return Budget(max_steps=40, max_usd=0.04, max_seconds=240)


class Ask(BaseModel):
    request: str = Field(min_length=10, max_length=3000, description="What you need, with every name, number and "
                         "figure the specialist has to use: it sees nothing else.")


class Report(BaseModel):
    report: str


class Stopped(ToolError):
    """A limit ended this member's work. The message is the reason."""


async def work(registry: Registry, messages: list, budget: Budget, state: dict, ask) -> dict | str:
    """One member's loop. A specialist ends by answering in plain text, which is its report. The supervisor
    ends when its submit_assessment is accepted. Anything else ends in Stopped, with the reason."""
    silent_turns = failed_turns = 0
    while True:
        why = budget.spent()  # the team's one budget: whoever is working when it runs out, stops
        if why:
            raise Stopped(why)
        reply = await ask(messages=messages, tools=registry.schemas(), max_tokens=1500, name=registry.actor,
                          target=f"step {budget.steps + 1}")
        budget.charge(reply.cost_usd)
        messages.append(reply.message)

        if not reply.tool_calls:
            if registry.actor != "supervisor":
                return reply.text[:REPORT_CHARS] or "(the report is empty)"
            silent_turns += 1
            if silent_turns == 2:
                raise Stopped("no_tool_call")
            messages.append({"role": "user", "content": "Use a tool. When you have everything, call submit_assessment."})
            continue
        silent_turns = 0

        any_ok, alone = False, len(reply.tool_calls) == 1
        for call in reply.tool_calls:
            if call["name"] == "submit_assessment" and not alone:
                result = {"ok": False, "error": "submit_assessment must be called alone, after you have read the "
                          "results of your other calls. Call it again, alone."}
            else:
                result = await registry.call(call["name"], call["arguments"], state)
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result, ensure_ascii=False)})
            if result["ok"] and call["name"] == "submit_assessment":
                return result["result"]
            any_ok = any_ok or result["ok"]
        failed_turns = 0 if any_ok else failed_turns + 1
        if failed_turns >= loop.MAX_FAILED_TURNS_IN_A_ROW:
            raise Stopped("repeated_errors")


def specialist(live: Registry, actor: str, system: str, budget: Budget, state: dict, ask):
    """The function behind ask_reader and ask_checker: a new conversation each time, with this actor's tools."""
    registry = live.for_actor(actor)  # the name that app/policy.py will see

    async def answer(given: Ask) -> dict:
        messages = [{"role": "system", "content": system},
                    {"role": "user", "content": f"Application {state['application_id']}. {given.request}"}]
        return {"report": await work(registry, messages, budget, state, ask)}
    return answer


async def assess(application_id: str, *, ask=llm.ask, base: Registry = REGISTRY, budget: Budget | None = None) -> dict:
    run_id, budget = runs.current_id(), budget or team_budget()
    state = {"application_id": application_id, "run_id": run_id, "design": "team", "calls": []}
    messages = [{"role": "system", "content": team_prompts.SUPERVISOR},
                {"role": "user", "content": f"Assess application {application_id}."}]
    loop.save(run_id, application_id, "running", 0, messages, budget, state)
    async with mcp_tools.connected(base) as live:
        supervisor = live.for_actor("supervisor")
        supervisor.tools["ask_reader"] = Tool(
            "ask_reader", "Asks the reader to read this application's folder and report what is in it.", Ask, Report,
            specialist(live, "reader", team_prompts.READER, budget, state, ask))
        supervisor.tools["ask_checker"] = Tool(
            "ask_checker", "Asks the checker to run checks in the registry, the sanctions list, the ratios, the customer "
            "record and the memory. It cannot see the folder or the reader's report.", Ask, Report,
            specialist(live, "checker", team_prompts.CHECKER, budget, state, ask))
        try:
            result = await work(supervisor, messages, budget, state, ask)
        except Stopped as why:
            result = loop.stopped(str(why))
    state["result"], state["turn"] = result, budget.steps
    status = "awaiting_approval" if run_id and loop.drafts_of(run_id) else "done"
    loop.save(run_id, application_id, status, budget.steps, messages, budget, state)
    return result
