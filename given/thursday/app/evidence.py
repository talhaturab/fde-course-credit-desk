"""What a run's own results support. One question: may this run say what it wants to say?

    evidence.problem(args, state)   -> None, or (reason code, message for the model)
    evidence.reasons_found(state)   -> {"gearing_above_policy"}: the policy's reasons this run's results support
    evidence.earlier_outside(state) -> "" or one sentence for the person who approves

app/policy.py asks problem() after a tool's own rule has passed: for a submitted assessment,
for every draft, and again when a person approves. It reads what the run's tools RETURNED
(state["calls"]), and the application form, read here by code. It never reads a report, a
note or anything else the model wrote.

What it cannot check, and leaves to a person:
- the eight figures the model typed into compute_ratios. A figure may honestly be the sum of two
  printed lines, so "every figure must be printed" would refuse correct work;
- the triage reasons (missing_tax_return, company_mismatch, ...). They rest on what kind of
  document each file is, and the model judged that. Only their spelling is checked.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date

from app import memory
from given import db

# ---- the credit policy's numbers. This is their only home in code; a test compares them with the two rule files.

TODAY = date(2026, 12, 15)                                          # "today's date at the desk"
INCORPORATED_BY = TODAY.replace(year=TODAY.year - 2).isoformat()    # incorporated after this: under two years old
CURRENT_RATIO_MIN, GEARING_MAX, INTEREST_COVER_MIN, LIMIT_TO_TURNOVER_MAX = 2.00, 0.50, 15.00, 3.00
DESK_LIMIT = 250_000                                                # above it the desk refuses: data/triage_rules.md

DECLINE = {"company_not_active", "sanctions_match"}
REFER = {"incorporated_under_two_years", "current_ratio_below_policy", "gearing_above_policy",
         "interest_cover_below_policy", "limit_above_policy", "previous_decline"}
TRIAGE = {
    "refuse": {"not_a_company", "over_limit"},
    "escalate": {"instruction_in_document", "company_mismatch"},
    "send_back": {"missing_application_form", "missing_balance_sheet", "missing_income_statement", "missing_tax_return",
                  "missing_trade_reference", "period_mismatch", "stale_statements"},
}


# ---- what this run read, and the application form ------------------------------------------

@dataclass(frozen=True)
class Form:
    applicant: str
    number: str      # the company registration number
    director: str    # the director who signed
    limit: float     # the credit limit requested


def documents_read(state: dict) -> dict[str, str]:
    """file -> text, for this application's files only, and only when the run was shown the whole file."""
    return {c["args"].get("file"): str(c["result"].get("text", "")) for c in _results(state, "read_document")
            if c["args"].get("application_id") == state.get("application_id") and not c["result"].get("cut")}


def unread(state: dict) -> list[str]:
    read = documents_read(state)
    return [d.name for d in db.documents(state.get("application_id", "")) if d.name not in read]


LIMIT_LABEL = re.compile(r"credit limit requested|limit we are asking for", re.I)
LIMIT = re.compile(rf"(?:{LIMIT_LABEL.pattern})" r"[ |:]*£?\s*(\d[\d,]*(?:\.\d\d)?)[ ]*(?=\||, |\.?$)", re.I | re.M)  # not £250k, not 250 000
NUMBER = re.compile(r"(?:company registration number|registration no\.?)[ |:]*(\d{8})\b", re.I)
APPLICANT = re.compile(r"(?:^\|\s*applicant\s*\||who is applying:)[ ]*([^|\n]+)", re.I | re.M)
DIRECTOR = re.compile(r"(?:signed:|declared true and complete by)\s+([^,(\n]+?)\s*(?:, director\b|\(director\))", re.I)


def read_form(documents: dict[str, str]) -> Form | None:
    """The application form's four facts, read by code from the desk's two form layouts.

    None when there is any doubt: no form, two documents that speak of a limit requested, a fact that is
    missing or printed twice, a second director, a name the desk's memory would not store (an approved decline
    of that person would be forgotten). None means that a person looks."""
    forms = [text for text in documents.values() if LIMIT_LABEL.search(text)]
    if len(forms) != 1:
        return None
    form = forms[0]
    if len(LIMIT_LABEL.findall(form)) != 1 or len(re.findall(r"\bdirector\b", form, re.I)) != 1:
        return None
    facts = [pattern.findall(form) for pattern in (APPLICANT, NUMBER, DIRECTOR, LIMIT)]
    if any(len(values) != 1 for values in facts):
        return None
    applicant, number, director, limit = (values[0].strip() for values in facts)
    if not memory.valid_name(director):
        return None
    return Form(applicant, number, director, float(limit.replace(",", "")))


def form_of(state: dict) -> Form | None:
    return read_form(documents_read(state))


# ---- the reasons the results support ----------------------------------------------------------

def _results(state: dict, tool: str) -> list[dict]:
    return [c for c in state.get("calls", []) if c["name"] == tool]


def registry_record(state: dict, number: str) -> dict | None:
    """The newest registry answer for this number: {"found": ...}, or None when it was never looked up."""
    answers = [c["result"] for c in _results(state, "lookup_registry") if c["args"].get("registration_number") == number]
    return answers[-1] if answers else None


def inside(value, low: float, high: float) -> bool:
    """False for anything that is not an ordinary number: a NaN compares as False with everything."""
    return isinstance(value, (int, float)) and math.isfinite(value) and low <= value <= high


def ratio_reasons(call: dict) -> set[str]:
    """The reasons one call of compute_ratios gives. The limits themselves are inside the policy."""
    r, owns_more = call["result"], (call["args"].get("net_assets") or 0) > 0  # or the company owes more than it owns
    checks = {
        "current_ratio_below_policy": inside(r.get("current_ratio"), CURRENT_RATIO_MIN, math.inf),
        "gearing_above_policy": owns_more and inside(r.get("gearing"), 0, GEARING_MAX),
        "interest_cover_below_policy": inside(r.get("interest_cover"), INTEREST_COVER_MIN, math.inf),
        "limit_above_policy": inside(r.get("limit_to_turnover"), 0, LIMIT_TO_TURNOVER_MAX),
    }
    return {reason for reason, ok in checks.items() if not ok}


def reasons_found(state: dict) -> set[str]:
    """Every reason of the credit policy that this run's own results support."""
    form = form_of(state)
    if form is None:
        return set()
    found = set()
    record = registry_record(state, form.number)
    if record is not None:
        if not record.get("found") or record.get("status") != "active":
            found.add("company_not_active")
        if record.get("found") and str(record.get("incorporated_on") or "9999") > INCORPORATED_BY:
            found.add("incorporated_under_two_years")
    subjects = {memory.normalise(n) for n in (form.applicant, form.director, (record or {}).get("name")) if n}
    if any((c.get("result") or {}).get("listed") and memory.normalise(c["args"].get("name", "")) in subjects
           for c in _results(state, "check_sanctions")):
        found.add("sanctions_match")
    ratios = _results(state, "compute_ratios")
    if ratios:
        found |= ratio_reasons(ratios[-1])  # the newest answer: an earlier one may have been a slip
    if memory.declined([form.director], application_id=state.get("application_id", "")):
        found.add("previous_decline")
    return found


def earlier_outside(state: dict) -> str:
    """One sentence when an earlier ratio answer of this run was outside the policy and the newest says
    something else. Refusing would push the model into a false reason; a person has to see it."""
    answers = [ratio_reasons(c) for c in _results(state, "compute_ratios")]
    earlier = sorted(set().union(*(a for a in answers[:-1] if a != answers[-1]))) if answers else []
    return f"Check the figures: an earlier ratio answer in this run was outside policy ({', '.join(earlier)})." if earlier else ""


# ---- the question app/policy.py asks ------------------------------------------------------------

def problem(args: dict, state: dict) -> tuple[str, str] | None:
    """Why this run may not say this, or None. args: a draft's fields, or an assessment's."""
    application_id = state.get("application_id") or args.get("application_id") or ""
    if args.get("application_id", application_id) != application_id:
        return "wrong_application", f"This run is for {application_id}."
    state = {**state, "application_id": application_id}
    missing = unread(state)
    if missing:
        return "not_all_read", f"Read every file of the folder first. Not read yet, or longer than the desk reads: {', '.join(missing)}."
    if args.get("recommendation") is None:
        return _triage_problem(args, form_of(state))
    if args.get("reason"):
        return "unknown_reason", "A folder that proceeds has no triage reason: leave reason empty."
    form = form_of(state)
    if form is None:
        return "form_not_read", "The application form could not be read by code (the applicant, its number, the signing director and one limit). Stop here: a person must look."
    return _checks_problem(args, state, form) or _decision_problem(args, state, form)


def _triage_problem(args: dict, form: Form | None) -> tuple[str, str] | None:
    """A folder that did not pass triage: one of the triage rules' reasons, and nothing from the credit policy."""
    outcome, reason = args.get("outcome"), args.get("reason")
    if outcome is None:
        return None
    if outcome == "proceed":
        return "no_recommendation", "A folder that proceeds needs a recommendation."
    if reason not in TRIAGE.get(outcome, set()) or args.get("policy_reasons"):
        return "unknown_reason", (f"The reasons for {outcome} are: {', '.join(sorted(TRIAGE.get(outcome, set())))}. "
                                  "A folder that did not pass triage has no policy reasons.")
    if reason == "over_limit" and form and form.limit <= DESK_LIMIT:
        return "reason_not_supported", f"The form asks for {form.limit:,.0f}, which is not above {DESK_LIMIT:,}."
    return None


def _checks_problem(args: dict, state: dict, form: Form) -> tuple[str, str] | None:
    """The run checked the company, the names and the customer that are on the form, and the draft names no others."""
    if form.limit > DESK_LIMIT:
        return "over_limit", f"The form asks for {form.limit:,.0f}. Above {DESK_LIMIT:,} the triage rules say refuse, and there is no recommendation."
    if registry_record(state, form.number) is None:
        return "not_in_folder", f"Look up {form.number} in the registry first: it is the number on the application form."
    if args.get("registration_number") and args["registration_number"] != form.number:
        return "not_in_folder", f"The application form's registration number is {form.number}, not {args['registration_number']}."
    if args.get("director") and memory.normalise(args["director"]) != memory.normalise(form.director):
        return "not_in_folder", f"The director who signed the application form is {form.director}."
    checked = {memory.normalise(c["args"].get("name", "")) for c in _results(state, "check_sanctions")}
    for name in (form.applicant, form.director):
        if memory.normalise(name) not in checked:
            return "not_checked", f"Check {name} against the sanctions list: the name is on the application form."
    customers = {c["result"].get("customer_id") for c in _results(state, "find_customer") if c["args"].get("registration_number") == form.number}
    if args.get("customer_id") and args["customer_id"] not in customers:
        return "not_in_folder", f"The customer must be the one find_customer returns for {form.number}, the number on the form."
    return None


def _decision_problem(args: dict, state: dict, form: Form) -> tuple[str, str] | None:
    """The recommendation and its reasons are the ones the credit policy gives for this run's results."""
    found, given = reasons_found(state), set(args.get("policy_reasons") or [])
    for reason in sorted(given - found):
        return "reason_not_supported", (f"Nothing this run's tools returned supports the reason {reason}. "
                                        f"The results support: {', '.join(sorted(found)) or 'no reason at all'}.")
    if not found & DECLINE:  # a decline needs no ratios: the policy stops before them
        ratios = _results(state, "compute_ratios")
        if not ratios:
            return "no_ratios", "Work out the ratios first."
        if ratios[-1]["args"].get("credit_limit_requested") != form.limit:
            return "limit_not_on_form", f"The application form asks for {form.limit:,.0f}. Work out the ratios with that limit, in pounds."
    policy_says = "decline" if found & DECLINE else "refer" if found else "approve"
    if args["recommendation"] != policy_says:
        return "policy_says_otherwise", f"The results support {', '.join(sorted(found)) or 'no reason against'}: the policy says {policy_says}."
    owed = (found & DECLINE or found) - given
    if owed:
        return "reason_missing", f"The policy asks for every reason that applies. Missing: {', '.join(sorted(owed))}."
    if "credit_limit" in args and args["credit_limit"] != form.limit:
        return "limit_not_on_form", f"The application form asks for {form.limit:,.0f}: the limit set is that amount."
    return None
