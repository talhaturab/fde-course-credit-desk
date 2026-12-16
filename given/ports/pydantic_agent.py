"""The single agent in Pydantic AI.   python -m given.show assess APP-0001 --design pydantic

Replaced: the loop, the model client, the message list, the budget (UsageLimits) and the check on the final
answer (a typed output).
Still yours: the registry, the policy, the drafts, the gate, the executor.

It does not go through given/llm.py. So the daily limit is asked once, here, before the run starts, and not
before every call; and each call is written to the database after the run, from what the library kept. It also
does not fold old results, and a killed run cannot be resumed.
"""
import os
from decimal import Decimal

from pydantic_ai import Agent, ModelRetry, Tool, ToolOutput
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import ModelResponse
from pydantic_ai.models.openrouter import OpenRouterModel, OpenRouterModelSettings
from pydantic_ai.providers.openrouter import OpenRouterProvider
from pydantic_ai.usage import UsageLimits

from app.agent import loop, mcp_tools
from app.agent.budget import Budget
from app.agent.tools import REGISTRY, Assessment
from given import db, llm, runs


def _as_tool(live, schema: dict, state: dict) -> Tool:
    """One tool of your registry, offered through the library. The policy still says yes or no."""
    form = schema["function"]

    async def call(**arguments):
        answer = await live.call(form["name"], arguments, state)
        return answer["result"] if answer["ok"] else answer
    return Tool.from_schema(call, form["name"], form["description"], form["parameters"])


async def assess(application_id: str, *, ask=None) -> dict:
    if ask is not None:
        raise RuntimeError("this design has its own model client, so a recording cannot be played to it")
    if db.spent_today() >= llm.DAILY_LIMIT_USD:
        raise llm.OverDailyLimit(f"Today's model spend has reached ${llm.DAILY_LIMIT_USD:.2f} (DAILY_LIMIT_USD in .env).")
    run_id, budget = runs.current_id(), Budget()
    state = {"application_id": application_id, "run_id": run_id, "design": "pydantic", "calls": []}
    model = OpenRouterModel(llm.FALLBACK, provider=OpenRouterProvider(api_key=os.environ["OPENROUTER_API_KEY"]))
    async with mcp_tools.connected(REGISTRY) as live:
        agent = Agent(
            model, instructions=loop.SYSTEM, retries=3,
            tools=[_as_tool(live, s, state) for s in live.schemas() if s["function"]["name"] != "submit_assessment"],
            output_type=ToolOutput(Assessment, name="submit_assessment"),
            model_settings=OpenRouterModelSettings(openrouter_provider={"only": llm.PROVIDERS}, temperature=0,
                                                   max_tokens=900 + llm.THINKING_TOKENS))

        @agent.output_validator
        async def through_the_policy(out: Assessment) -> Assessment:
            answer = await live.call("submit_assessment", out.model_dump(mode="json"), state)
            if not answer["ok"]:
                raise ModelRetry(answer["error"])
            return out

        limits = UsageLimits(request_limit=budget.max_steps, cost_limit=Decimal(str(budget.max_usd)))
        with agent.parallel_tool_call_execution_mode("sequential"):  # a draft may depend on the call before it
            async with agent.iter(f"Assess application {application_id}.", usage_limits=limits) as run:
                try:
                    async for _ in run:
                        pass
                    result = run.result.output.model_dump(mode="json")
                except UsageLimitExceeded as err:
                    result = loop.stopped(f"usage_limit: {err}"[:80])
                finally:
                    _write_down(run)
                usage = run.usage
    cost = float(getattr(usage, "cost", None) or 0)
    status = "awaiting_approval" if run_id and loop.drafts_of(run_id) else "done"
    db.save_state(run_id, application_id, status, usage.requests, [], {"steps": usage.requests, "usd": cost},
                  {**state, "result": result}, runs.steps())
    return result


def _write_down(run) -> None:
    """Each model call of the library, in the desk's own tables: what given/llm.py does for your loop."""
    for n, message in enumerate((m for m in run.all_messages() if isinstance(m, ModelResponse)), 1):
        usage, cost = message.usage, float(getattr(message.usage, "cost", None) or 0)
        db.add_call(llm.FALLBACK, True, usage.input_tokens, usage.output_tokens, cost, 0.0)
        runs.add_step("model", "pydantic_ai", target=f"step {n}", model=llm.FALLBACK, answered_by=message.model_name or "",
                      cost_usd=cost, tokens_in=usage.input_tokens, cached_tokens=usage.cache_read_tokens,
                      tokens_out=usage.output_tokens, fell_back=True)
