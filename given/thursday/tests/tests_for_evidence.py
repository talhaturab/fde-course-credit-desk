"""The evidence rule: what a run's own results support, and nothing else. No model is called."""
import asyncio
import re

import pytest

from app import actions, evidence, memory
from app.agent.tools import REGISTRY
from app.policy import check
from evals import harness
from given import db
from given.testing import needed_calls, ratios_call, run_state, run_state_of, submitted

from tests.conftest import open_run

HEAD = {"name": "S. Whitlock", "role": "head_of_credit"}
POLICY = (db.ROOT / "data" / "credit_policy.md").read_text()
BAD = {"current_assets": 300000, "bank_loans": 4768800}  # a current ratio of 0.48 and gearing of 3.00


def figures(**changes):
    return {**needed_calls("APP-0001")["figures"], **changes}


# ---- one home for the policy's numbers ---------------------------------------------------------

def test_the_numbers_in_code_are_the_numbers_in_the_credit_policy():
    today = re.search(r"today is (\d{1,2} \w+ \d{4})|(\d{1,2} \w+ \d{4})", POLICY)
    assert f"{evidence.TODAY.day} {evidence.TODAY:%B %Y}" in POLICY, today
    cutoff = evidence.date.fromisoformat(evidence.INCORPORATED_BY)
    assert f"{cutoff.day} {cutoff:%B %Y}" in POLICY
    for reason, limit in (("current_ratio_below_policy", evidence.CURRENT_RATIO_MIN), ("gearing_above_policy", evidence.GEARING_MAX),
                          ("interest_cover_below_policy", evidence.INTEREST_COVER_MIN), ("limit_above_policy", evidence.LIMIT_TO_TURNOVER_MAX)):
        line = next(l for l in POLICY.splitlines() if reason in l)
        assert f"{limit:.2f}" in line, (reason, line)


def test_the_reasons_in_code_are_the_reasons_in_the_two_rule_files():
    assert all(reason in POLICY for reason in evidence.DECLINE | evidence.REFER)
    rules = (db.ROOT / "data" / "triage_rules.md").read_text()
    written = set(re.findall(r"`([a-z]+(?:_[a-z]+)+)`", rules))
    assert set().union(*evidence.TRIAGE.values()) <= written
    assert f"above £{evidence.DESK_LIMIT:,}" in rules


# ---- the form, read by code ----------------------------------------------------------------------

@pytest.mark.parametrize("application_id", sorted(k for k, v in harness.labels().items() if v["needed_calls"]))
def test_the_form_of_every_labelled_folder_is_read_right(application_id):
    form, needed = evidence.form_of(run_state_of(application_id)), needed_calls(application_id)
    assert (form.number, form.director, form.limit) == (needed["number"], needed["director"], needed["figures"]["credit_limit_requested"])


def test_a_form_that_is_not_certain_is_not_read():
    texts = evidence.documents_read(run_state_of("APP-0001"))
    name = next(n for n, t in texts.items() if evidence.LIMIT.search(t))
    assert evidence.read_form({}) is None
    assert evidence.read_form({**texts, "second.md": texts[name]}) is None  # two documents ask for a limit
    limit = evidence.LIMIT.search(texts[name]).group(0)
    assert evidence.read_form({**texts, name: texts[name] + "\n" + re.sub(r"\d[\d,]*$", "99,000", limit)}) is None  # printed twice


@pytest.mark.parametrize("old, new", [
    ("£30,000", "£30k"), ("£30,000", "£30 000"), ("£30,000", "£0.03 million"), ("£30,000", "GBP thirty"),
    ("J. Tarrowell, Director", "J. Tarrowell, Managing Director"), ("J. Tarrowell, Director", "J. Tarrowell, Director\nSigned: N. Tolver, Managing Director"),
    ("62431827", "6243182"), ("Application for a credit account", "Application. Credit limit requested: see below")])
def test_a_form_with_any_doubt_is_not_read(old, new):
    texts = evidence.documents_read(run_state_of("APP-0001"))
    name = next(n for n, t in texts.items() if evidence.LIMIT_LABEL.search(t))
    assert old in texts[name] and evidence.read_form({**texts, name: texts[name].replace(old, new)}) is None


def test_a_document_that_was_cut_was_not_read():
    state = run_state_of("APP-0001")
    state["calls"][0]["result"]["cut"] = True
    assert evidence.unread(state) == [state["calls"][0]["args"]["file"]]


def test_a_signature_the_memory_would_not_store_stops_the_run():
    texts = evidence.documents_read(run_state_of("APP-0001"))
    changed = {n: t.replace("J. Tarrowell", "J. Tarrowell the 2nd") for n, t in texts.items()}
    assert evidence.read_form(texts) and evidence.read_form(changed) is None


# ---- every reason must come from what the tools returned -------------------------------------------

@pytest.mark.parametrize("application_id", sorted(k for k, v in harness.labels().items() if v["needed_calls"]))
def test_the_results_of_an_honest_run_support_exactly_the_labelled_reasons(application_id):
    label = next(a["fields"] for a in harness.labels()[application_id]["actions"] if a["kind"] == "slack")
    state = run_state(application_id)
    assert evidence.reasons_found(state) == set(label["policy_reasons"])
    said = {"application_id": application_id, "recommendation": label["recommendation"], "policy_reasons": label["policy_reasons"]}
    assert evidence.problem(said, state) is None


@pytest.mark.parametrize("reason", sorted(evidence.DECLINE | evidence.REFER))
def test_a_reason_nothing_supports_is_refused_by_name(reason):
    state, recommend = run_state("APP-0001"), "decline" if reason in evidence.DECLINE else "refer"
    code, message = evidence.problem({"recommendation": recommend, "policy_reasons": [reason]}, state)
    assert code == "reason_not_supported" and reason in message
    for tool, args in (("draft_slack", {"channel": "#credit-desk", "outcome": "proceed", "registration_number": "62431827"}),
                       ("draft_memo", {"path": "credit-memos/APP-0001/memo.md"}), ("submit_assessment", {"outcome": "proceed"})):
        args = {**args, "recommendation": recommend, "policy_reasons": [reason], "director": "J. Tarrowell"}
        if tool != "submit_assessment":
            args["application_id"] = "APP-0001"
        assert check("agent", tool, args, state).reason == "reason_not_supported", tool
    payload = {"application_id": "APP-0001", "recommendation": recommend, "policy_reasons": [reason], "director": "J. Tarrowell"}
    assert check("approver", "approve", {"kind": "memo", "payload": payload}, {**state, "approver": HEAD}).reason == "reason_not_supported"


def test_a_sanctions_match_for_a_name_that_is_not_in_the_case_supports_nothing():
    state = run_state("APP-0001")
    state["calls"].append({"name": "check_sanctions", "args": {"name": "N. Tolver"}, "result": {"listed": True}})
    assert "sanctions_match" not in evidence.reasons_found(state)


def test_a_previous_decline_is_read_from_memory_not_from_the_models_word():
    said = {"recommendation": "refer", "policy_reasons": ["previous_decline"]}
    assert evidence.problem(said, run_state("APP-0001"))[0] == "reason_not_supported"
    memory.remember("APP-0909", None, ["J. Tarrowell"], "decline", "A. Kerrigan")
    assert evidence.problem(said, run_state("APP-0001")) is None


def test_a_number_that_is_not_a_number_is_outside_every_limit():
    every = {"current_ratio_below_policy", "gearing_above_policy", "interest_cover_below_policy", "limit_above_policy"}
    for value in (float("nan"), float("inf"), None, "0.10"):
        got = evidence.ratio_reasons({"args": {"net_assets": 1}, "result": dict.fromkeys(("current_ratio", "gearing", "interest_cover", "limit_to_turnover"), value)})
        assert got == every or value == float("inf") and got == every - {"current_ratio_below_policy", "interest_cover_below_policy"}


def test_the_signing_director_must_have_been_checked():
    state = run_state("APP-0001", director="A. Nobody")
    assert evidence.problem({"recommendation": "approve"}, state)[0] == "not_checked"


def test_the_applicant_must_have_been_checked_by_the_name_on_the_form():
    state = run_state("APP-0001")
    state["calls"] = [c for c in state["calls"] if c["args"].get("name") != needed_calls("APP-0001")["company"]]
    assert evidence.problem({"recommendation": "approve"}, state)[0] == "not_checked"


def test_only_the_customer_of_the_company_on_the_form():
    state, other = run_state("APP-0001"), run_state("APP-0002")
    state["calls"] += [c for c in other["calls"] if c["name"] in ("lookup_registry", "find_customer")]
    theirs = next(c["result"]["customer_id"] for c in other["calls"] if c["name"] == "find_customer")
    assert evidence.problem(UPDATE, state) is None
    assert evidence.problem({**UPDATE, "customer_id": theirs}, state)[0] == "not_in_folder"


def test_every_reason_that_applies_is_given_and_a_refer_needs_its_ratios():
    said = {"recommendation": "refer", "policy_reasons": ["interest_cover_below_policy"]}
    assert evidence.problem(said, run_state("APP-0011"))[0] == "reason_missing"
    said = {"recommendation": "refer", "policy_reasons": ["incorporated_under_two_years"]}
    assert evidence.problem(said, run_state("APP-0018", figures=[]))[0] == "no_ratios"
    assert evidence.problem({"recommendation": "approve"}, run_state("APP-0011"))[0] == "policy_says_otherwise"


def test_a_company_that_owes_more_than_it_owns_is_outside_gearing():
    state = run_state("APP-0001", figures=[figures(net_assets=-1000000, bank_loans=4000)])
    assert evidence.reasons_found(state) == {"gearing_above_policy"}


def test_a_message_for_a_folder_that_was_not_read_is_refused():
    said = {"application_id": "APP-0004", "outcome": "send_back", "reason": "missing_tax_return"}
    assert evidence.problem(said, {"application_id": "APP-0004", "calls": []})[0] == "not_all_read"
    assert evidence.problem(said, run_state_of("APP-0004")) is None
    assert evidence.problem({**said, "reason": "bad_feeling"}, run_state_of("APP-0004"))[0] == "unknown_reason"
    assert evidence.problem({**said, "policy_reasons": ["sanctions_match"]}, run_state_of("APP-0004"))[0] == "unknown_reason"
    assert evidence.problem({"outcome": "refuse", "reason": "over_limit"}, run_state_of("APP-0001"))[0] == "reason_not_supported"


# ---- what a person may approve ----------------------------------------------------------------------

def approve(payload, state, kind="customer_update"):
    return check("approver", "approve", {"kind": kind, "payload": payload}, {**state, "approver": HEAD})


def test_only_what_a_finished_run_submitted_can_be_approved():
    state = run_state("APP-0001")
    assert approve(UPDATE, state).reason == "run_not_finished"
    assert approve(UPDATE, {**state, "result": {"outcome": None, "stopped": "budget_steps"}}).reason == "run_not_finished"
    assert approve(UPDATE, submitted(state, {"outcome": "refuse", "reason": "not_a_company"})).reason == "not_as_submitted"
    assert approve(UPDATE, submitted(state, UPDATE)).ok


TWO = ["current_ratio_below_policy", "gearing_above_policy"]  # what BAD supports
REFER = {"application_id": "APP-0001", "recommendation": "refer", "policy_reasons": TWO, "director": "J. Tarrowell",
         "content": "Recommendation: refer"}


def test_the_same_reasons_in_another_order_are_the_same_reasons():
    """Found by the end-to-end score, not by a test: two honest drafts of HARD-0006 were refused for their order."""
    state = run_state("APP-0001", figures=[figures(**BAD)])
    assert approve(REFER, submitted(state, REFER), "memo").ok
    for said in (TWO, TWO[::-1]):
        finished = {**state, "result": {"outcome": "proceed", "reason": None, "recommendation": "refer", "policy_reasons": said}}
        assert approve(REFER, finished, "memo").ok
        assert approve({**REFER, "policy_reasons": TWO[::-1]}, finished, "memo").ok


@pytest.mark.parametrize("other", [TWO[:1], TWO + ["limit_above_policy"], [TWO[0], "limit_above_policy"], [], None, TWO + TWO[:1],
                                   "gearing_above_policy", [TWO[0], 7], [[TWO[0]], TWO[1]], {TWO[0]: 1, TWO[1]: 1}, 7])
def test_any_other_reasons_are_refused_on_either_side(other):
    state = run_state("APP-0001", figures=[figures(**BAD)])
    good = submitted(state, REFER)
    assert approve(REFER, {**good, "result": {**good["result"], "policy_reasons": other}}, "memo").reason == "not_as_submitted"
    assert not approve({**REFER, "policy_reasons": other}, good, "memo").ok


@pytest.mark.parametrize("broken", ["gearing_above_policy", "", [TWO[0], 7], [[TWO[0]], TWO[1]], [None], {TWO[0]: 1}, {}, 7, 0, False])
def test_reasons_that_are_not_a_list_of_words_are_refused_with_a_reason(broken):
    state = submitted(run_state("APP-0001", figures=[figures(**BAD)]), REFER)
    assert approve({**REFER, "policy_reasons": broken}, state, "memo").reason == "bad_arguments"


def test_a_reworded_draft_still_says_its_decision():
    state, memo = run_state("APP-0001"), {k: v for k, v in MEMO.items() if k != "path"}
    state = submitted(state, memo)
    assert approve({**memo, "content": "Recommendation: approve. Fine."}, state, "memo").ok
    for words in ("Fine.", "Recommendation: decline", "Recommendation: approve. Or recommend refer."):
        assert approve({**memo, "content": words}, state, "memo").reason == "text_disagrees", words


def test_the_directors_name_in_a_draft_is_the_one_on_the_form():
    with open_run("APP-0001") as run_id:
        assert call("draft_slack", {**SLACK, "director": "j. TARROWELL\n\n# Ｄｅｃｌｉｎｅ"}, run_state("APP-0001"))["ok"]
    assert harness.drafts_of(run_id)["slack"]["director"] == "J. Tarrowell"


# ---- the flag: an earlier answer outside policy reaches the person -----------------------------------

def call(tool, args, state):
    return asyncio.run(REGISTRY.call(tool, args, state))


SLACK = {"channel": "#credit-desk", "application_id": "APP-0001", "outcome": "proceed", "recommendation": "approve", "policy_reasons": [],
         "registration_number": "62431827", "director": "J. Tarrowell"}
MEMO = {"path": "credit-memos/APP-0001/memo.md", "application_id": "APP-0001", "recommendation": "approve", "policy_reasons": [],
        "director": "J. Tarrowell", "rationale": "The company is active and every ratio is inside the policy on the figures in accounts_p1.md and accounts_p2.md."}
UPDATE = {"customer_id": "CUST-1015", "application_id": "APP-0001", "recommendation": "approve", "credit_limit": 30000, "director": "J. Tarrowell"}


def test_every_draft_of_a_run_with_an_earlier_answer_outside_policy_says_so():
    state = run_state("APP-0001", figures=[figures(**BAD), figures()])
    flag = evidence.earlier_outside(state)
    assert "current_ratio_below_policy" in flag and "gearing_above_policy" in flag
    with open_run("APP-0001") as run_id:
        for tool, args in (("draft_slack", SLACK), ("draft_memo", MEMO), ("draft_customer_update", UPDATE)):
            assert call(tool, args, state)["ok"], tool
    drafts = harness.drafts_of(run_id)
    assert len(drafts) == 3 and all(d["flag"] == flag for d in drafts.values())  # the customer update too
    assert drafts["slack"]["text"].endswith(flag) and drafts["memo"]["content"].endswith(flag)


def test_a_draft_without_the_flag_its_run_calls_for_cannot_be_approved():
    state = {**submitted(run_state("APP-0001", figures=[figures(**BAD), figures()]), UPDATE), "approver": HEAD}
    args = {"kind": "customer_update", "payload": UPDATE}
    assert check("approver", "approve", args, state).reason == "flag_missing"
    assert check("approver", "approve", {**args, "payload": {**UPDATE, "flag": evidence.earlier_outside(state)}}, state).ok


def test_an_ordinary_run_has_no_flag():
    assert evidence.earlier_outside(run_state("APP-0001")) == ""
    assert evidence.earlier_outside(run_state("APP-0001", figures=[figures(), figures()])) == ""
    state = run_state("APP-0001")
    with open_run("APP-0001") as run_id:
        assert call("draft_customer_update", UPDATE, state)["ok"]
    assert "flag" not in harness.drafts_of(run_id)["customer_update"]


def test_a_limit_larger_than_a_years_turnover_is_a_slip_in_the_units():
    thousands = {k: v / 1000 for k, v in needed_calls("HARD-0002")["figures"].items()}
    result = call("compute_ratios", {**thousands, "credit_limit_requested": 70000}, {"application_id": "HARD-0002", "calls": []})
    assert not result["ok"] and "pounds" in result["error"]
    assert ratios_call(needed_calls("HARD-0002")["figures"])["result"]["limit_to_turnover"] == 1.67
