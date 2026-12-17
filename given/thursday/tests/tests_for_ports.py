"""The two ports keep the desk's rules. Scripted replies: no model is called."""
import asyncio

import pytest

from evals import harness
from given import db
from tests.conftest import open_run
from tests.test_team import N, SLACK, SUBMIT, Script, files


def script(last=SLACK):
    return Script(choose_next_step=[[("read_document", {"application_id": "APP-0009", "file": f}) for f in files()],
                                    [("lookup_registry", {"registration_number": N["number"]}), ("check_sanctions", {"name": N["company"]}),
                                     ("check_sanctions", {"name": N["director"]})], [last], [SUBMIT]])


def test_the_langgraph_port_drafts_through_the_policy_and_saves_for_the_gate():
    from given.ports import langgraph_agent
    with open_run("APP-0009") as run_id:
        result = asyncio.run(langgraph_agent.assess("APP-0009", ask=script()))
    saved = db.load_state(run_id)
    assert result["recommendation"] == "decline" and list(harness.drafts_of(run_id)) == ["slack"]
    assert saved["facts"]["design"] == "langgraph" and saved["status"] == "awaiting_approval"
    approve = ("draft_slack", {**SLACK[1], "recommendation": "approve", "policy_reasons": []})
    with open_run("APP-0009") as run_id:
        asyncio.run(langgraph_agent.assess("APP-0009", ask=script(approve)))
    assert harness.drafts_of(run_id) == {}


def test_the_pydantic_port_asks_the_daily_limit_before_it_starts(monkeypatch):
    from given import llm
    from given.ports import pydantic_agent
    monkeypatch.setattr(db, "spent_today", lambda: 99.0)
    with open_run("APP-0009"), pytest.raises(llm.OverDailyLimit):
        asyncio.run(pydantic_agent.assess("APP-0009"))
