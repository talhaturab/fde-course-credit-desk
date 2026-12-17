"""The loop, with a scripted fake model and fake tools. No model is called."""
import asyncio

from pydantic import BaseModel

from app.agent import context
from app.agent.budget import Budget
from app.agent.loop import assess
from app.agent.registry import Registry
from app.policy import ALLOWED


def allow_all(actor, tool, args, state):
    return ALLOWED

from app.agent.tools import Assessment
from given.llm import Reply


def tool_call(name: str, arguments: dict, n: int = 0) -> dict:
    return {"id": f"call_{name}_{n}", "name": name, "arguments": arguments}


class ScriptedModel:
    """Stands in for llm.ask: gives the next reply of a script, and records what it was sent."""
    def __init__(self, *replies, cost: float = 0.0001, tokens_in: int = 100):
        self.replies, self.sent, self.cost, self.tokens_in = list(replies), [], cost, tokens_in

    async def __call__(self, *, messages, tools, **_):
        self.sent.append(list(messages))
        calls = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]  # the last reply repeats
        message = {"role": "assistant", "content": "", "tool_calls": [
            {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": "{}"}} for c in calls]}
        return Reply(tool_calls=calls, message=message, cost_usd=self.cost, tokens_in=self.tokens_in)


class FileIn(BaseModel):
    file: str


class TextOut(BaseModel):
    text: str


def fake_tools() -> Registry:
    registry = Registry(check=allow_all, offered=lambda actor, tool: True)  # these fake tools have no policy entry

    @registry.add("read_document", "Fake.", FileIn, TextOut)
    async def read_document(given: FileIn) -> dict:
        if given.file == "broken.md":
            raise RuntimeError("disk error")
        return {"text": "x" * 2000}

    @registry.add("submit_assessment", "Fake.", Assessment, Assessment)
    async def submit(given: Assessment) -> Assessment:
        return given
    return registry


SUBMIT = tool_call("submit_assessment", {"documents": [{"file": "a.md", "type": "other"}], "outcome": "send_back",
                                        "reason": "missing_tax_return"})


def run(model, **kw):
    return asyncio.run(assess("APP-0001", ask=model, registry=fake_tools(), **kw))


def test_it_ends_when_the_model_submits():
    model = ScriptedModel([tool_call("read_document", {"file": "a.md"})], [SUBMIT])
    result = run(model)
    assert result["outcome"] == "send_back" and "stopped" not in result
    assert len(model.sent) == 2
    assert model.sent[1][-1]["role"] == "tool"  # the second call saw the first call's result


def test_a_model_that_never_submits_is_stopped_by_the_step_budget():
    model = ScriptedModel([tool_call("read_document", {"file": "a.md"})])
    result = run(model, budget=Budget(max_steps=5))
    assert result["stopped"] == "budget_steps" and result["outcome"] is None
    assert len(model.sent) == 5


def test_the_dollar_budget_stops_it_too():
    model = ScriptedModel([tool_call("read_document", {"file": "a.md"})], cost=0.004)
    assert run(model, budget=Budget(max_usd=0.01))["stopped"] == "budget_usd"
    assert len(model.sent) == 3


def test_a_bad_call_goes_back_to_the_model_and_the_run_goes_on():
    model = ScriptedModel([tool_call("read_document", {"wrong": 1})], [tool_call("no_such_tool", {})], [SUBMIT])
    result = run(model)
    assert result["outcome"] == "send_back"
    assert '"ok": false' in model.sent[1][-1]["content"]


def test_three_failed_turns_in_a_row_stop_the_run():
    model = ScriptedModel([tool_call("read_document", {"file": "broken.md"})])
    assert run(model)["stopped"] == "repeated_errors"
    assert len(model.sent) == 3
    # three bad calls in ONE reply are one failed turn: the model is shown the errors and goes on
    three = [tool_call("read_document", {"file": "broken.md"}, n) for n in range(3)]
    assert run(ScriptedModel(three, [SUBMIT]))["outcome"] == "send_back"


def test_a_submit_that_does_not_validate_is_not_the_end():
    bad = tool_call("submit_assessment", {"documents": [], "outcome": "proceed"})  # proceed needs a recommendation
    model = ScriptedModel([bad], [SUBMIT])
    assert run(model)["outcome"] == "send_back"


def test_prose_twice_stops_the_run():
    model = ScriptedModel([])
    assert run(model)["stopped"] == "no_tool_call"
    assert len(model.sent) == 2


def test_compaction_folds_old_results_and_keeps_the_newest():
    reads = [[tool_call("read_document", {"file": f"{i}.md"}, i)] for i in range(4)]
    model = ScriptedModel(*reads, [SUBMIT], tokens_in=5000)
    run(model, context_limit=1000)
    last = model.sent[-1]
    results = [m["content"] for m in last if m["role"] == "tool"]
    assert sum('"folded"' in r for r in results) == 2 and "xxxx" in results[-1]
    assert context.size(last) < context.size(model.sent[-1][:2]) + 3000


def test_compact_keeps_notes_and_short_results():
    long_text = "x" * 2000
    messages = [
        {"role": "assistant", "tool_calls": [{"id": "1", "function": {"name": "save_note", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "1", "content": '{"ok": true, "result": {"saved": true}}'},
        {"role": "assistant", "tool_calls": [{"id": "2", "function": {"name": "read_document", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "2", "content": '{"ok": true, "result": {"text": "%s"}}' % long_text},
        {"role": "assistant", "tool_calls": [{"id": "3", "function": {"name": "check_sanctions", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "3", "content": '{"ok": true, "result": {"match": false}}'},
    ]
    out = context.compact(messages, keep_last=0)
    assert "saved" in out[1]["content"] and '"folded"' in out[3]["content"] and "match" in out[5]["content"]
    assert context.size(out) < context.size(messages)
    assert context.compact(out, keep_last=0) == out  # folding twice changes nothing
