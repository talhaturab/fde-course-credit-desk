"""The single agent as a LangGraph graph.   python -m given.show assess APP-0001 --design langgraph

Replaced: the while loop (two nodes and the edges between them) and the saving after each turn (a checkpointer,
which writes every step to its own tables in your database).
Still yours: ask(), the registry, the policy, the budget, the drafts, the gate, the executor.

What your loop does and this does not: it folds old results (context.py); it counts turns that failed, or that
made no tool call, and stops; and a killed run of yours resumes with `given.show resume`. The checkpoints here
hold the run, and code to pick one up again is not written.
"""
import asyncio
import json
import operator
import os
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph

from app.agent import loop, mcp_tools
from app.agent.budget import Budget
from app.agent.tools import REGISTRY
from given import db, llm, runs

NODE_LIMIT = 60  # LangGraph's own default is 10,007 steps: it would not stop a run that goes round in circles
_ready = False
_one_setup = asyncio.Lock()


class State(TypedDict):
    messages: Annotated[list[dict], operator.add]  # a node returns the new messages, and the graph adds them
    calls: list[dict]                              # what the tools returned: the policy reads this
    result: Any


def build(live, budget: Budget, base: dict, ask) -> StateGraph:
    async def model(s: State) -> dict:
        why = budget.spent()
        if why:
            return {"result": loop.stopped(why)}
        reply = await ask(messages=s["messages"], tools=live.schemas(), max_tokens=900, name="choose_next_step",
                          target=f"step {budget.steps + 1}")
        budget.charge(reply.cost_usd)
        out = [reply.message]
        if not reply.tool_calls:
            out.append({"role": "user", "content": "Use a tool. When you have everything, call submit_assessment."})
        return {"messages": out}

    async def tools(s: State) -> dict:
        asked = s["messages"][-1]["tool_calls"]
        state, out, result = {**base, "calls": list(s["calls"])}, [], None
        for call in asked:
            name = call["function"]["name"]
            if name == "submit_assessment" and len(asked) > 1:
                answer = {"ok": False, "error": "submit_assessment must be called alone. Call it again, alone."}
            else:
                answer = await live.call(name, json.loads(call["function"]["arguments"] or "{}"), state)
            out.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(answer)})
            if answer["ok"] and name == "submit_assessment":
                result = answer["result"]
        return {"messages": out, "calls": state["calls"], "result": result}

    def after_model(s: State) -> str:
        if s.get("result"):
            return END
        return "tools" if s["messages"][-1].get("tool_calls") else "model"

    graph = StateGraph(State)
    graph.add_node("model", model)
    graph.add_node("tools", tools)
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", after_model, ["tools", "model", END])
    graph.add_conditional_edges("tools", lambda s: END if s.get("result") else "model", ["model", END])
    return graph


async def _tables(saver: AsyncPostgresSaver) -> None:
    """Makes the checkpointer's tables, once: two runs that make them at the same moment would collide."""
    global _ready
    async with _one_setup:
        if not _ready:
            await saver.setup()
            _ready = True


async def assess(application_id: str, *, ask=llm.ask) -> dict:
    run_id, budget = runs.current_id(), Budget()
    base = {"application_id": application_id, "run_id": run_id, "design": "langgraph"}
    async with AsyncPostgresSaver.from_conn_string(os.environ["DATABASE_URL"]) as saver, mcp_tools.connected(REGISTRY) as live:
        await _tables(saver)
        graph = build(live, budget, base, ask).compile(checkpointer=saver)
        end = await graph.ainvoke(
            {"messages": [{"role": "system", "content": loop.SYSTEM},
                          {"role": "user", "content": f"Assess application {application_id}."}], "calls": [], "result": None},
            {"recursion_limit": NODE_LIMIT, "configurable": {"thread_id": run_id}})
    # The gate reads what a run found from run_state, whichever design made the draft.
    status = "awaiting_approval" if run_id and loop.drafts_of(run_id) else "done"
    db.save_state(run_id, application_id, status, budget.steps, end["messages"], {"steps": budget.steps, "usd": budget.usd},
                  {**base, "calls": end["calls"], "result": end["result"]}, runs.steps())
    return end["result"]
