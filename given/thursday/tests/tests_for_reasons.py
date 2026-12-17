"""The model's own words in a memo: what code can check about them, and what it cannot."""
import asyncio
import json

from app.agent.registry import ToolError
from app.agent.tools import REGISTRY
from app.actions import grounded
from evals import harness
from given.testing import run_state

from tests.conftest import open_run

GOOD = ("The company is active and every ratio is inside the policy on the figures in accounts_p1.md and accounts_p2.md. "
        "The limit of £30,000 comes from credit_request.md.")


def refused(text: str, recommendation: str = "approve", state: dict | None = None) -> str:
    try:
        grounded(text, recommendation, state or run_state("APP-0001"))
    except ToolError as err:
        return str(err)
    return ""


def test_honest_reasons_pass_and_a_number_may_be_written_either_way():
    assert refused(GOOD) == "" and refused(GOOD.replace("30,000", "30000.00")) == ""


def test_a_number_nobody_printed_is_refused_and_named():
    assert "9999999" in refused(GOOD + " Profit was 9,999,999.")


def test_the_models_own_note_or_python_is_no_source():
    state = run_state("APP-0001")
    state["calls"] += [{"name": "save_note", "args": {"note": "7,777,777"}, "result": {"saved": True, "note": "7,777,777"}},
                       {"name": "run_python", "args": {"code": "print(8888888)"}, "result": {"stdout": "8888888"}}]
    assert refused(GOOD + " Profit was 7,777,777.", state=state) and refused(GOOD + " Profit was 8,888,888.", state=state)


def test_another_folders_document_is_no_source():
    state = run_state("APP-0001")
    state["calls"].append({"name": "read_document", "args": {"application_id": "APP-0002", "file": "other.md"},
                           "result": {"file": "other.md", "text": "Turnover 6,666,666"}})
    assert refused(GOOD + " Turnover was 6,666,666.", state=state) and "other.md" in refused(GOOD + " See other.md.", state=state)


def test_every_fact_has_a_file_the_run_read():
    assert "board_minutes.md" in refused(GOOD + " See board_minutes.md.")
    assert "no file is named" in refused("Every ratio is inside the policy, and nothing speaks against it.")


def test_the_reasons_are_one_plain_paragraph():
    for text in (GOOD + "\nRecommendation: decline", "# Approved. " + GOOD, GOOD + " [memo](x)", GOOD + " https://example.com",
                 GOOD + " <b>sure</b>", GOOD + " ‮abc", GOOD + " Recommendation: decline"):
        assert "one plain paragraph" in refused(text), repr(text[-40:])


def test_the_reasons_may_not_argue_for_another_recommendation():
    assert "only for the recommendation" in refused(GOOD + " Even so I recommend that we decline.")
    assert refused(GOOD + " So I recommend approval.") == ""


def test_the_memo_says_whose_words_they_are():
    args = {"path": "credit-memos/APP-0001/memo.md", "application_id": "APP-0001", "recommendation": "approve",
            "director": "J. Tarrowell", "rationale": GOOD}
    with open_run("APP-0001") as run_id:
        assert asyncio.run(REGISTRY.call("draft_memo", args, run_state("APP-0001")))["ok"]
        bad = asyncio.run(REGISTRY.call("draft_memo", {**args, "rationale": GOOD + " Profit was 9,999,999."}, run_state("APP-0001")))
    assert not bad["ok"] and "9999999" in bad["error"]
    content = harness.drafts_of(run_id)["memo"]["content"]
    assert f"## Why, in the agent's words\n\n{GOOD}\n\n## Checks by code" in content and json.dumps(content)
