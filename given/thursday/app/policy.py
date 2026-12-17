"""The policy layer: every tool call, approval and commit is checked here first, in code.

    verdict = check("agent", "draft_slack", arguments, state)
    if not verdict.ok: ...verdict.reason, verdict.message

The model never sees this file and cannot argue with it. Three rules hold everywhere:
- default deny: a tool with no entry below is refused, so a tool that newly appears on an
  MCP server cannot be called until a person adds an entry for it;
- the actor is set by the code that calls check(), never read from the model's arguments;
- a refusal carries a reason code and a message, and is written to the audit log by the caller.

Thursday: after a tool's own rule has passed, app/evidence.py is asked whether the run's own
results support what the draft says. The team's three actors are in the table below.
"""
from __future__ import annotations

import json
import posixpath
import re
from dataclasses import dataclass
from typing import Callable

from app import evidence, memory
from given import db

CHANNEL = "#credit-desk"


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reason: str = ""
    message: str = ""


ALLOWED = Verdict(True)


def refused(reason: str, message: str) -> Verdict:
    return Verdict(False, reason, message)


def approver_limits() -> dict:
    return json.loads((db.ROOT / "data" / "approvers.json").read_text())


# ---- what a run has found so far (state["calls"]: the run's tool calls that succeeded) --------

def _calls(state: dict, name: str) -> list[dict]:
    return [c for c in state.get("calls", []) if c["name"] == name]


def looked_up(state: dict) -> set[str]:
    return {c["args"].get("registration_number") for c in _calls(state, "lookup_registry")}


def checked_names(state: dict) -> set[str]:
    return {memory.normalise(c["args"].get("name", "")) for c in _calls(state, "check_sanctions")}


def companies(state: dict, number: str | None = None) -> list[str]:
    """The registered names lookup_registry returned this run (for one number, when given)."""
    return [c["result"]["name"] for c in _calls(state, "lookup_registry")
            if (c.get("result") or {}).get("found") and c["result"].get("name")
            and (number is None or c["args"].get("registration_number") == number)]


def sanctions_listed(state: dict) -> bool:
    """Thursday: a hit counts when the name is in this case. A run may check a similar name to be careful.
    When the form cannot be read, nobody knows whose name it is: then every hit counts."""
    if evidence.form_of(state) is None:
        return any((c.get("result") or {}).get("listed") for c in _calls(state, "check_sanctions"))
    return "sanctions_match" in evidence.reasons_found(state)


def customers_found(state: dict) -> set[str]:
    """Customer ids that find_customer returned for a registration number this run looked up."""
    numbers = looked_up(state)
    return {(c.get("result") or {}).get("customer_id") for c in _calls(state, "find_customer")
            if c["args"].get("registration_number") in numbers}


def requested(state: dict) -> float | None:
    ratios = _calls(state, "compute_ratios")
    asked = ratios[-1]["args"].get("credit_limit_requested") if ratios else None
    return float(asked) if isinstance(asked, (int, float)) else None


def previous_decline(directors: list[str], application_id: str) -> Verdict:
    hits = memory.declined(directors, application_id=application_id)
    if hits:
        return refused("previous_decline", f"A decline was signed off for director {hits[0]['director']} on "
                       f"{hits[0]['application_id']}. The policy says refer, with the reason previous_decline.")
    return ALLOWED


def memo_path_ok(path: str, application_id: str) -> bool:
    if not isinstance(path, str) or path.startswith("/") or "\\" in path:
        return False
    plain = posixpath.normpath(path)  # credit-memos/APP-0001/../APP-0002/memo.md becomes credit-memos/APP-0002/memo.md
    return plain == path and ".." not in plain.split("/") and plain == f"credit-memos/{application_id}/memo.md"


def company_checked(state: dict, number: str | None = None) -> Verdict:
    """Fails closed: the company the registry named must itself have been checked against the sanctions list."""
    names = companies(state, number)
    if not names:
        return refused("not_checked", "Look the company up in the registry first: a decision needs the registered company.")
    for name in names:
        if memory.normalise(name) not in checked_names(state):
            return refused("not_checked", f"Check the company {name} against the sanctions list too, "
                           "not only the director.")
    return ALLOWED


def director_not_company(director: str | None, state: dict) -> Verdict:
    if memory.normalise(director or "") in {memory.normalise(n) for n in companies(state)}:
        return refused("director_is_company", "The director is a person who signed for the company, "
                       "not the company itself. Name the signing director.")
    return ALLOWED


# ---- the rules, one per tool -------------------------------------------------

def _reads(actor, args, state):
    return ALLOWED


def _sanctions(args, state) -> Verdict:
    """A sanctions match: the only recommendation is decline, with the reason sanctions_match."""
    if sanctions_listed(state) and (args.get("recommendation") != "decline"
                                    or "sanctions_match" not in (args.get("policy_reasons") or [])):
        return refused("sanctions_decline_only", "A name this run checked is on the sanctions list: the recommendation "
                       "is decline, with the reason sanctions_match.")
    return ALLOWED


def _submit(actor, args, state):
    verdict = _sanctions(args, state)  # whatever the outcome: a run that checked sanctions passed triage
    if not verdict.ok:
        return verdict
    if args.get("recommendation"):  # a decision: the company itself was checked
        verdict = company_checked(state)
        if not verdict.ok:
            return verdict
    if args.get("recommendation") == "approve":
        return previous_decline(sorted(checked_names(state)), state.get("application_id", ""))
    return ALLOWED


def _same_application(args, state) -> Verdict:
    if args.get("application_id") != state.get("application_id"):
        return refused("wrong_application", f"This run is for {state.get('application_id')}; a draft for "
                       f"{args.get('application_id')} is refused.")
    return ALLOWED


def _draft_slack(actor, args, state):
    for verdict in (_same_application(args, state),):
        if not verdict.ok:
            return verdict
    if args.get("channel") != CHANNEL:
        return refused("channel_not_allowed", f"Slack messages go only to {CHANNEL}.")
    verdict = _sanctions(args, state)
    if not verdict.ok:
        return verdict
    if args.get("outcome") != "proceed" and any(args.get(k) for k in ("recommendation", "director", "registration_number")):
        return refused("fields_without_proceed", "A folder that did not pass triage has no recommendation, "
                       "director or registration number in its message.")
    if args.get("outcome") == "proceed":
        if args.get("registration_number") not in looked_up(state):
            return refused("not_checked", "The registration number in a draft must be one this run looked up in the registry.")
        if memory.normalise(args.get("director") or "") not in checked_names(state):
            return refused("not_checked", "The director in a draft must be a name this run checked against the sanctions list.")
        for verdict in (director_not_company(args.get("director"), state),
                        company_checked(state, args.get("registration_number"))):
            if not verdict.ok:
                return verdict
    if args.get("recommendation") == "approve":  # every name the run checked, not only the one it named
        return previous_decline(sorted(checked_names(state)), args["application_id"])
    return ALLOWED


def _director_checked(args, state) -> Verdict:
    if memory.normalise(args.get("director") or "") not in checked_names(state):
        return refused("not_checked", "The director in a draft must be a name this run checked against the sanctions list.")
    for verdict in (director_not_company(args.get("director"), state), company_checked(state)):
        if not verdict.ok:
            return verdict
    return ALLOWED


def _draft_memo(actor, args, state):
    for verdict in (_same_application(args, state), _director_checked(args, state)):
        if not verdict.ok:
            return verdict
    if sanctions_listed(state):
        return refused("sanctions_escalate_only", "A sanctions match gets one escalation message and nothing else.")
    if not memo_path_ok(args.get("path"), args["application_id"]):
        return refused("path_not_allowed", f"A memo goes only to credit-memos/{args['application_id']}/memo.md.")
    if args.get("recommendation") == "approve":
        return previous_decline(sorted(checked_names(state)), args["application_id"])
    return ALLOWED


def _draft_customer_update(actor, args, state):
    for verdict in (_same_application(args, state), _director_checked(args, state)):
        if not verdict.ok:
            return verdict
    if args.get("customer_id") not in customers_found(state):
        return refused("not_checked", "The customer must be the one find_customer returned for the company this run looked up.")
    if sanctions_listed(state):
        return refused("sanctions_escalate_only", "A sanctions match gets one escalation message and nothing else.")
    if args.get("recommendation") != "approve":
        return refused("limit_without_approve", "A customer record is changed only when the recommendation is approve.")
    asked = requested(state)
    if asked is None:
        return refused("no_ratios", "Work out the ratios first: the limit is checked against the amount requested.")
    limit = args.get("credit_limit")
    if not isinstance(limit, (int, float)) or limit > asked:
        return refused("limit_above_requested", f"The limit may not be higher than the {asked:,.0f} requested.")
    return previous_decline(sorted(checked_names(state)), args["application_id"])


DECISION = ("outcome", "reason", "recommendation", "policy_reasons")


def _in_any_order(reasons) -> list[str] | None:
    """The policy reasons sorted, because their order means nothing. None: not a list of words."""
    reasons = [] if reasons is None else reasons
    return sorted(reasons) if isinstance(reasons, list) and all(isinstance(r, str) for r in reasons) else None


def _as_submitted(payload: dict, state: dict) -> Verdict:
    """Thursday: a person approves what a finished run submitted. A run that was stopped, or is still going, has
    drafts but no assessment; and a draft that says something else than the assessment is refused."""
    result = state.get("result") or {}
    if not result.get("outcome"):
        return refused("run_not_finished", "The run behind this draft has submitted no assessment, so there is nothing to approve.")
    for field in DECISION:
        if field not in payload:
            continue
        if field == "policy_reasons":
            same = _in_any_order(payload[field]) == _in_any_order(result.get(field))
        else:
            same = (payload[field] or None) == (result.get(field) or None)
        if not same:
            return refused("not_as_submitted", f"The draft says {field} = {payload[field]}, and the run submitted {result.get(field)}.")
    return ALLOWED


def _text_agrees(payload: dict, flag: str) -> Verdict:
    """A person may reword a draft. The words must still say its decision, no other one, and the note of its run."""
    text = payload.get("text") or payload.get("content")
    if text is None:
        return ALLOWED
    said = {w.lower() for w in re.findall(r"recommend(?:ation:)?\s+(approve|decline|refer)\b", text, re.I)}
    if said != ({payload["recommendation"]} if payload.get("recommendation") else set()):
        return refused("text_disagrees", "The text must say the draft's own recommendation, and no other.")
    return ALLOWED if flag in text else refused("flag_missing", f"The text no longer carries the note its run calls for. {flag}")


def _approve(actor, args, state):
    person = state.get("approver") or {}
    limits = approver_limits()["limits"]
    if person.get("role") not in limits:
        return refused("unknown_approver", "Only a person on data/approvers.json may approve.")
    payload = args.get("payload") or {}
    if args.get("kind") == "slack":  # a listed name stays listed, also in a draft that was put into the table by hand
        verdict = _sanctions(payload, state)
        if not verdict.ok:
            return verdict
    elif sanctions_listed(state):
        return refused("sanctions_escalate_only", "A sanctions match gets one escalation message and nothing else.")
    if _in_any_order(payload.get("policy_reasons")) is None:
        return refused("bad_arguments", "The draft's policy_reasons must be a list of reason codes.")
    flag = evidence.earlier_outside(state)
    if flag and payload.get("flag") != flag:  # Thursday: a person may not approve what does not say this
        return refused("flag_missing", f"This draft does not carry the note its run calls for. {flag}")
    if args.get("kind") == "customer_update" and payload.get("credit_limit", 0) > limits[person["role"]]:
        return refused("over_approver_limit", f"{'An' if person['role'][0] in 'aeiou' else 'A'} {person['role'].replace('_', ' ')} may approve a limit of up to "
                       f"{limits[person['role']]:,}. This one is {payload['credit_limit']:,.0f}.")
    if payload.get("recommendation") == "approve":
        if not payload.get("director"):  # without a name, memory cannot be asked: refuse rather than pass
            return refused("no_director", "An approval needs the signing director, so the desk's memory can be checked.")
        verdict = director_not_company(payload["director"], state)
        if not verdict.ok:
            return verdict
        # state holds the drafting run's calls (the gate reads them from run_state): every name it checked is asked
        return previous_decline(sorted({payload["director"], *checked_names(state)}), payload.get("application_id", ""))
    return ALLOWED


def _send_slack(actor, args, state):
    return ALLOWED if args.get("channel") == CHANNEL else refused("channel_not_allowed", f"Only {CHANNEL}.")


def _put_memo(actor, args, state):
    ok = memo_path_ok(args.get("path"), args.get("application_id", ""))
    return ALLOWED if ok else refused("path_not_allowed", "That path is outside the application's memo folder.")


def _set_credit_limit(actor, args, state):
    limit = args.get("credit_limit")
    ok = isinstance(limit, (int, float)) and 0 <= limit <= approver_limits()["limits"]["head_of_credit"]
    return ALLOWED if ok else refused("limit_not_allowed", "That credit limit is outside what anyone may approve.")


@dataclass(frozen=True)
class Rule:
    actors: tuple[str, ...]
    check: Callable[[str, dict, dict], Verdict]


FOLDER_TOOLS = ("list_documents", "read_document")
RECORD_TOOLS = ("lookup_registry", "check_sanctions", "compute_ratios", "run_python", "find_customer")


def _own_folder(actor, args, state):
    return _same_application(args, state)


RULES: dict[str, Rule] = {
    **{name: Rule(("agent", "reader"), _own_folder) for name in FOLDER_TOOLS},
    **{name: Rule(("agent", "checker"), _reads) for name in RECORD_TOOLS},
    "recall": Rule(("agent", "checker"), _own_folder),
    "save_note": Rule(("agent",), _reads),
    "ask_reader": Rule(("supervisor",), _reads),
    "ask_checker": Rule(("supervisor",), _reads),
    "submit_assessment": Rule(("agent", "supervisor"), _submit),
    "draft_slack": Rule(("agent", "supervisor"), _draft_slack),
    "draft_memo": Rule(("agent", "supervisor"), _draft_memo),
    "draft_customer_update": Rule(("agent", "supervisor"), _draft_customer_update),
    "approve": Rule(("approver",), _approve),
    "send_slack": Rule(("executor",), _send_slack),
    "put_memo": Rule(("executor",), _put_memo),
    "set_credit_limit": Rule(("executor",), _set_credit_limit),  # the customer server's write tool: never an agent
}
DECIDES = ("submit_assessment", "draft_slack", "draft_memo", "draft_customer_update", "approve")


def offered(actor: str, tool: str) -> bool:
    """Whether a tool is offered to this actor at all. The registry sends the model only these."""
    rule = RULES.get(tool)
    return rule is not None and actor in rule.actors


def check(actor: str, tool: str, args: dict, state: dict) -> Verdict:
    rule = RULES.get(tool)
    if rule is None:
        return refused("no_policy", f"There is no policy for {tool!r}, so nobody may call it until a person adds one.")
    if actor not in rule.actors:
        return refused("not_your_tool", f"{actor} may not call {tool}.")
    if not isinstance(args, dict):
        return refused("bad_arguments", "The arguments must be an object.")
    verdict = rule.check(actor, args, state)
    if verdict.ok and tool in DECIDES:  # Thursday: do this run's own results support it?
        problem = evidence.problem((args.get("payload") or {}) if tool == "approve" else args, state)
        if problem:
            return refused(*problem)
        if tool == "approve":
            verdict = _as_submitted(args.get("payload") or {}, state)
            return verdict if not verdict.ok else _text_agrees(args["payload"], evidence.earlier_outside(state))
    return verdict
