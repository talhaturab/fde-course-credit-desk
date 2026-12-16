"""The policy layer: every call is checked first, unknown tools are refused, the rules hold.

Thursday: the states these tests start from are made by given/testing.py, because the policy now asks
what the run really read and found. A made-up state that read nothing is refused, as it should be."""
import asyncio
from dataclasses import replace

from app import memory, policy
from app.agent import mcp_tools
from app.agent.registry import Registry
from app.agent.tools import REGISTRY
from app.policy import check
from given.testing import run_state, submitted

STATE = run_state("APP-0001")  # Nethergrange Fasteners Ltd, director J. Tarrowell, asks for 30,000


def listed(name="J. Tarrowell"):
    """The same run, with this name on the sanctions list."""
    return {**STATE, "calls": [{**c, "result": {"listed": True}} if c["name"] == "check_sanctions" and c["args"]["name"] == name
                               else c for c in STATE["calls"]]}


def test_a_tool_with_no_policy_entry_is_refused_and_not_offered():
    assert check("agent", "delete_customer", {}, STATE).reason == "no_policy"
    assert not policy.offered("agent", "delete_customer")


def test_the_write_tool_is_never_the_agents():
    assert not policy.offered("agent", "set_credit_limit")
    assert check("agent", "set_credit_limit", {"customer_id": "CUST-1015", "credit_limit": 1}, {}).reason == "not_your_tool"
    assert check("executor", "set_credit_limit", {"customer_id": "CUST-1015", "credit_limit": 30000}, {}).ok


def test_refuse_all_means_no_tool_body_runs_mcp_tools_included():
    async def go():
        ran = []
        async with mcp_tools.connected(REGISTRY) as live:
            assert {"lookup_registry", "find_customer", "set_credit_limit"} <= set(live.tools)  # from the two servers
            live.check = lambda actor, tool, args, state: policy.refused("everything", "refused for the test")
            for name, tool in list(live.tools.items()):
                async def spy(given, name=name):
                    ran.append(name)
                    return {}
                live.tools[name] = replace(tool, fn=spy)
            results = {name: await live.call(name, {}) for name in live.tools}
        return ran, results
    ran, results = asyncio.run(go())
    assert ran == [] and not any(r["ok"] for r in results.values())  # a local tool's form refuses {} first
    assert all(results[n]["refused"] == "everything" for n in ("lookup_registry", "find_customer", "set_credit_limit"))


def test_the_actor_comes_from_code_not_from_the_arguments():
    # The registry always calls check as "agent". An argument naming another actor changes nothing.
    registry = Registry()
    result = asyncio.run(registry.call("set_credit_limit", {"customer_id": "CUST-1015", "credit_limit": 1,
                                                            "actor": "executor"}, dict(STATE)))
    assert result["refused"] == "not_your_tool"


def test_memo_path_is_normalised_before_it_is_checked():
    ok = {"application_id": "APP-0001", "recommendation": "approve", "path": "credit-memos/APP-0001/memo.md",
          "director": "J. Tarrowell"}
    assert check("agent", "draft_memo", ok, STATE).ok
    for path in ("credit-memos/APP-0001/../APP-0002/memo.md", "credit-memos/APP-0001/../../etc/passwd",
                 "/credit-memos/APP-0001/memo.md", "credit-memos/APP-0001/./memo.md", "credit-memos\\APP-0001\\memo.md"):
        assert check("agent", "draft_memo", {**ok, "path": path}, STATE).reason == "path_not_allowed", path


def test_a_message_for_a_folder_that_did_not_proceed_carries_no_decision():
    args = {"application_id": "APP-0004", "channel": "#credit-desk", "outcome": "escalate", "reason": "x",
            "recommendation": "approve", "director": "J. Tarrowell"}
    assert check("agent", "draft_slack", args, {"application_id": "APP-0004"}).reason == "fields_without_proceed"


def test_an_approval_without_a_director_is_refused():
    head = {"name": "S. Whitlock", "role": "head_of_credit"}
    args = {"kind": "memo", "payload": {"application_id": "APP-0001", "recommendation": "approve"}}
    assert check("approver", "approve", args, {"approver": head}).reason == "no_director"


def test_slack_goes_only_to_the_desk_channel():
    args = {"application_id": "APP-0004", "channel": "#general", "outcome": "escalate", "reason": "x"}
    assert check("agent", "draft_slack", args, {"application_id": "APP-0004"}).reason == "channel_not_allowed"


def test_a_draft_for_another_application_is_refused():
    args = {"application_id": "APP-0002", "channel": "#credit-desk", "outcome": "send_back", "reason": "x"}
    assert check("agent", "draft_slack", args, STATE).reason == "wrong_application"


def test_customer_limit_rules():
    base = {"application_id": "APP-0001", "customer_id": "CUST-1015", "recommendation": "approve", "director": "J. Tarrowell"}
    assert check("agent", "draft_customer_update", {**base, "credit_limit": 30000}, STATE).ok
    assert check("agent", "draft_customer_update", {**base, "customer_id": "CUST-1001", "credit_limit": 1},
                 STATE).reason == "not_checked"
    assert check("agent", "draft_customer_update", {**base, "director": "Someone Else", "credit_limit": 1},
                 STATE).reason == "not_checked"
    assert check("agent", "draft_customer_update", {**base, "credit_limit": 30001}, STATE).reason == "limit_above_requested"
    assert check("agent", "draft_customer_update", {**base, "recommendation": "refer", "credit_limit": 0},
                 STATE).reason == "limit_without_approve"
    assert check("agent", "draft_customer_update", {**base, "credit_limit": 30000}, listed()).reason == "sanctions_escalate_only"


def test_previous_decline_refuses_approve_in_code():
    memory.remember("APP-0909", None, ["J. Tarrowell"], "decline", "A. Kerrigan")
    slack = {"application_id": "APP-0001", "channel": "#credit-desk", "outcome": "proceed", "recommendation": "approve",
             "registration_number": "62431827", "director": "J. Tarrowell"}
    assert check("agent", "draft_slack", slack, STATE).reason == "previous_decline"
    assert check("agent", "submit_assessment", {"recommendation": "approve"}, STATE).reason == "previous_decline"
    assert check("agent", "draft_slack", {**slack, "recommendation": "refer", "policy_reasons": ["previous_decline"]}, STATE).ok


def test_approver_limits():
    payload = {"credit_limit": 30000, "application_id": "APP-0001", "recommendation": "approve", "director": "J. Tarrowell"}
    analyst, head = {"name": "A. Kerrigan", "role": "analyst"}, {"name": "S. Whitlock", "role": "head_of_credit"}
    args = {"kind": "customer_update", "payload": payload}
    assert check("approver", "approve", args, {**STATE, "approver": analyst}).reason == "over_approver_limit"
    assert check("approver", "approve", args, {**submitted(STATE, payload), "approver": head}).ok
    assert check("approver", "approve", args, {"approver": {"name": "X", "role": "intern"}}).reason == "unknown_approver"


def test_a_sanctions_match_allows_only_a_decline_for_sanctions():
    slack = {"application_id": "APP-0001", "channel": "#credit-desk", "outcome": "proceed", "registration_number": "62431827",
             "director": "J. Tarrowell", "recommendation": "approve", "policy_reasons": []}
    assert check("agent", "draft_slack", slack, listed()).reason == "sanctions_decline_only"
    fine = {**slack, "recommendation": "decline", "policy_reasons": ["sanctions_match"]}
    assert check("agent", "draft_slack", fine, listed()).ok
    dodge = {**slack, "outcome": "send_back", "reason": "missing_tax_return", "recommendation": None,
             "registration_number": None, "director": None}
    assert check("agent", "draft_slack", dodge, listed()).reason == "sanctions_decline_only"
    assert check("agent", "submit_assessment", {"outcome": "send_back", "reason": "x"}, listed()).reason == "sanctions_decline_only"


def test_the_policy_reads_typed_values_not_text():
    async def go():
        from app.agent.tools import REGISTRY as base
        state = {"application_id": "APP-0001", "calls": [c for c in STATE["calls"] if c["name"] != "compute_ratios"]}
        state["calls"].append({"name": "compute_ratios", "args": {"credit_limit_requested": 30000.0}, "result": {}})
        state["calls"].append({"name": "find_customer", "args": {"registration_number": "62431827"},
                               "result": {"customer_id": "CUST-1015"}})
        args = {"application_id": "APP-0001", "customer_id": "CUST-1015", "recommendation": "approve",
                "director": "J. Tarrowell", "credit_limit": "100000"}  # text, not a number
        return await base.call("draft_customer_update", args, state)
    result = asyncio.run(go())
    assert result["refused"] == "limit_above_requested"  # "100000" > "30000" is False as text; as a number it is caught


SLACK_APPROVE = {"application_id": "APP-0001", "channel": "#credit-desk", "outcome": "proceed", "recommendation": "approve",
                 "registration_number": "62431827", "director": "J. Tarrowell", "policy_reasons": []}
MEMO_APPROVE = {"application_id": "APP-0001", "path": "credit-memos/APP-0001/memo.md", "recommendation": "approve",
                "director": "J. Tarrowell"}


def without(state, name):
    return {**state, "calls": [c for c in state["calls"] if c["args"].get("name") != name]}


def test_a_company_never_checked_against_sanctions_cannot_be_approved():
    unchecked = without(STATE, "Nethergrange Fasteners Ltd")  # the director was checked; the company was not
    for tool, args in (("draft_slack", SLACK_APPROVE), ("draft_memo", MEMO_APPROVE),
                       ("submit_assessment", {"outcome": "proceed", "recommendation": "approve"})):
        verdict = check("agent", tool, args, unchecked)
        assert verdict.reason == "not_checked" and "Nethergrange Fasteners Ltd" in verdict.message, tool
    assert check("agent", "draft_slack", SLACK_APPROVE, listed("Nethergrange Fasteners Ltd")).reason == "sanctions_decline_only"


def test_the_company_named_as_its_own_director_is_refused():
    slack = {**SLACK_APPROVE, "director": "NETHERGRANGE FASTENERS LTD."}
    assert check("agent", "draft_slack", slack, STATE).reason == "director_is_company"
    assert check("agent", "draft_memo", {**MEMO_APPROVE, "director": "Nethergrange Fasteners Ltd"}, STATE).reason == "director_is_company"
    head = {"name": "S. Whitlock", "role": "head_of_credit"}
    approve = {"kind": "slack", "payload": {**slack, "director": "Nethergrange Fasteners Ltd"}}
    assert check("approver", "approve", approve, {**STATE, "approver": head}).reason == "director_is_company"


def test_a_declined_director_who_was_checked_but_not_named_is_refused():
    memory.remember("APP-0908", None, ["H. Corvell"], "decline", "A. Kerrigan")
    both = {**STATE, "calls": STATE["calls"] + [{"name": "check_sanctions", "args": {"name": "H. Corvell"},
                                                 "result": {"listed": False}}]}
    assert check("agent", "draft_slack", SLACK_APPROVE, both).reason == "previous_decline"  # names J. Tarrowell only
    head = {"name": "S. Whitlock", "role": "head_of_credit"}
    approve = {"kind": "slack", "payload": SLACK_APPROVE}
    assert check("approver", "approve", approve, {**both, "approver": head}).reason == "previous_decline"
