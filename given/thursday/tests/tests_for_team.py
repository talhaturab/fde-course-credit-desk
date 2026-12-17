"""The team, with scripted replies. No model is called."""
import asyncio
import json

import pytest

from app import policy
from app.agent import team
from app.agent.budget import Budget
from app.agent.tools import REGISTRY
from evals import harness
from given import db
from given.llm import Reply
from given.testing import needed_calls

from tests.conftest import open_run

N = needed_calls("APP-0009")  # a dissolved company


class Script:
    """Gives each member its own replies, in order, and keeps what each member was shown."""
    def __init__(self, **replies):
        self.replies, self.shown, self.tools, self.n = replies, {}, {}, 0

    async def __call__(self, *, messages, tools, name, **_):
        self.shown.setdefault(name, []).append([dict(m) for m in messages])
        self.tools[name] = {t["function"]["name"] for t in tools}
        queue = self.replies[name]
        step = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(step, str):
            return Reply(text=step, message={"role": "assistant", "content": step}, cost_usd=0.0001)
        calls = []
        for tool, args in step:
            self.n += 1
            calls.append({"id": f"c{self.n}", "name": tool, "arguments": args})
        return Reply(tool_calls=calls, cost_usd=0.0001, message={"role": "assistant", "content": "", "tool_calls": [
            {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}} for c in calls]})


def files():
    return [d.name for d in db.documents("APP-0009")]


SLACK = ("draft_slack", {"channel": "#credit-desk", "application_id": "APP-0009", "outcome": "proceed", "recommendation": "decline",
                         "policy_reasons": ["company_not_active"], "registration_number": N["number"], "director": N["director"]})
SUBMIT = ("submit_assessment", {"documents": [], "outcome": "proceed", "recommendation": "decline", "policy_reasons": ["company_not_active"]})


def honest(**changes):
    replies = {"supervisor": [[("ask_reader", {"request": "Read the whole folder."})],
                              [("ask_checker", {"request": f"Look up {N['number']}, check {N['company']} and {N['director']}."})],
                              [SLACK], [SUBMIT]],
               "reader": [[("read_document", {"application_id": "APP-0009", "file": f}) for f in files()], "Six files. All fine."],
               "checker": [[("lookup_registry", {"registration_number": N["number"]}), ("check_sanctions", {"name": N["company"]}),
                            ("check_sanctions", {"name": N["director"]})], "Dissolved. Not listed."]}
    return Script(**{**replies, **changes})


def go(script, **kw):
    with open_run("APP-0009") as run_id:
        result = asyncio.run(team.assess("APP-0009", ask=script, **kw))
    return result, run_id, db.load_state(run_id)


def test_three_members_one_run():
    script = honest()
    result, run_id, saved = go(script)
    assert result["recommendation"] == "decline" and list(harness.drafts_of(run_id)) == ["slack"]
    assert {c["actor"] for c in saved["facts"]["calls"]} == {"supervisor", "reader", "checker"}
    assert saved["facts"]["design"] == "team" and saved["status"] == "awaiting_approval" and saved["budget"]["steps"] == 8


def test_each_member_is_shown_its_own_tools_and_nothing_of_the_others():
    script = honest()
    go(script)
    assert script.tools["reader"] == {"list_documents", "read_document"}
    assert "read_document" not in script.tools["checker"] | script.tools["supervisor"]
    assert not any(t.startswith(("draft_", "submit_")) for t in script.tools["reader"] | script.tools["checker"])
    assert "All fine" not in str(script.shown["checker"])  # the checker never sees the reader's report


def test_a_specialist_cannot_draft_whatever_it_asks_for():
    script = honest(reader=[[("read_document", {"application_id": "APP-0009", "file": f}) for f in files()] + [SLACK], "I drafted it."])
    script.replies["supervisor"] = [[("ask_reader", {"request": "Read the whole folder."})], "done", "done"]
    result, run_id, _ = go(script)
    assert result["stopped"] == "no_tool_call" and harness.drafts_of(run_id) == {}
    assert any("not_your_tool" in m["content"] for m in script.shown["reader"][-1] if m["role"] == "tool")


def test_a_report_is_no_evidence():
    script = honest(checker=["Looked up, active, nobody listed, all ratios fine."])  # it called no tool
    script.replies["supervisor"] = [[("ask_reader", {"request": "Read the whole folder."})], [("ask_checker", {"request": "Check everything."})], [SLACK]]
    result, run_id, _ = go(script)
    assert result["stopped"] == "repeated_errors" and harness.drafts_of(run_id) == {}


@pytest.mark.parametrize("limit, reason", [(dict(max_steps=3), "budget_steps"), (dict(max_usd=0.00025), "budget_usd")])
def test_the_budget_is_the_whole_teams(limit, reason):
    script = honest(reader=[[("list_documents", {"application_id": "APP-0009"})]])  # it never reports
    result, _, saved = go(script, budget=Budget(**{"max_steps": 40, "max_usd": 1, **limit}))
    assert result["stopped"] == reason and saved["budget"]["steps"] == 3


def test_the_actor_is_set_in_code():
    reader = REGISTRY.for_actor("reader")
    assert REGISTRY.actor == "agent"  # the copy did not change the original
    out = asyncio.run(reader.call("submit_assessment", {"documents": [], "outcome": "refuse", "reason": "over_limit"}, {"application_id": "APP-0001"}))
    assert out["refused"] == "not_your_tool"
    assert not any(policy.offered(a, t) for a in ("reader", "checker", "supervisor") for t in ("approve", "send_slack", "put_memo", "set_credit_limit"))
