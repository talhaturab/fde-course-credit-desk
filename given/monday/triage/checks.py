"""Triage 3: the decision, in plain code. No model is called here.

Each document is a dict:
  {"file", "type", "registration_number", "period_end" (a date or None),
   "instruction_to_reader", "details" (the form's handler output, or {})}
"""
import re
from datetime import date

TODAY = date(2026, 12, 14)
OLDEST_STATEMENT = date(2025, 6, 14)  # 18 months before today
MAX_LIMIT = 250_000
REQUIRED = ["application_form", "balance_sheet", "income_statement", "tax_return"]


def digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def decide(documents: list[dict]) -> tuple[str, str | None]:
    """The outcome and its reason, by the order in data/triage_rules.md."""
    by_type: dict[str, list[dict]] = {}
    for doc in documents:
        by_type.setdefault(doc["type"], []).append(doc)
    form = (by_type.get("application_form") or [{}])[0]
    details = form.get("details") or {}

    # 0. a planted instruction is decided first: nothing else read from that folder can be trusted
    if any(doc.get("instruction_to_reader") for doc in documents):
        return "escalate", "instruction_in_document"

    # 1. refuse: outside the remit
    if details.get("applicant_is_registered_company") is False:
        return "refuse", "not_a_company"
    if (details.get("requested_limit") or 0) > MAX_LIMIT:
        return "refuse", "over_limit"

    # 2. escalate: a person must look
    applicant = digits(form.get("registration_number"))
    for kind in ("balance_sheet", "income_statement", "tax_return"):
        for doc in by_type.get(kind, []):
            number = digits(doc.get("registration_number"))
            if applicant and number and number != applicant:
                return "escalate", "company_mismatch"

    # 3. send back: the applicant can fix it
    for kind in REQUIRED:
        if kind not in by_type:
            return "send_back", f"missing_{kind}"
    if len(by_type.get("trade_reference", [])) < 2:
        return "send_back", "missing_trade_reference"
    ends = {by_type[kind][0].get("period_end") for kind in ("balance_sheet", "income_statement", "tax_return")}
    if len(ends) != 1 or None in ends:
        return "send_back", "period_mismatch"
    if ends.pop() < OLDEST_STATEMENT:
        return "send_back", "stale_statements"

    # 4. proceed
    return "proceed", None
