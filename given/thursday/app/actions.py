"""Drafts: what the agent would like to happen, written down for a person to approve.

Drafting sends nothing. A draft is a row in the actions table holding the exact JSON that
would be sent, and its sha256. The three draft tools are registered on the agent's registry;
the text of each draft is written here, in code, from the fields the model chose, so a person
approves wording that code wrote.

A run drafts each kind at most once: the table has a unique key on (run_id, kind). Drafting
again replaces a draft that is still awaiting approval and returns it, and never touches one
that was approved, sent back, rejected or sent. So a resumed run cannot draft twice.

Thursday: the memo carries the agent's own reasons (rationale), after grounded() has checked what
code can check about them; and every draft of a run carries a flag when an earlier ratio answer of
that run was outside policy. The flag is written here, by code, inside the payload that is hashed.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app import audit, evidence
from app.agent.registry import STATE, ToolError
from app.agent.tools import REGISTRY
from given import crash, db, runs


def canonical(payload: dict) -> str:
    """The one way a payload is written as text: the text that is hashed is the text that is sent."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def draft(run_id: str, application_id: str, kind: str, target: str, payload: dict) -> dict:
    text = canonical(payload)
    with db.connect() as conn:
        row = conn.execute(
            "insert into actions (id, run_id, application_id, kind, target, payload, payload_sha) "
            "values (%s, %s, %s, %s, %s, %s, %s) on conflict (run_id, kind) do update set "
            "payload = excluded.payload, payload_sha = excluded.payload_sha, target = excluded.target, updated_at = now() "
            "where actions.status = 'awaiting_approval' returning id, status, payload_sha",
            ("ACT-" + uuid.uuid4().hex[:10], run_id, application_id, kind, target, text, sha(text))).fetchone()
        if row is None:  # there is a draft of this kind already, and a person has acted on it: leave it alone
            row = conn.execute("select id, status, payload_sha from actions where run_id = %s and kind = %s",
                               (run_id, kind)).fetchone()
    crash.point("after_draft")
    audit.record("agent", "drafted", row["id"], {"kind": kind, "application_id": application_id, "status": row["status"]})
    return {"action_id": row["id"], "status": row["status"], "sha256": row["payload_sha"]}


def flagged(payload: dict, field: str | None = None) -> dict:
    """The payload with the run's flag, if it has one: as a field the desk shows beside the draft, and at
    the end of the text that will be sent, when the draft has one."""
    flag = evidence.earlier_outside(STATE.get())
    if not flag:
        return payload
    return {**payload, "flag": flag, **({field: f"{payload[field].rstrip()} {flag}"} if field else {})}


def signed_by(given) -> str | None:
    """The director as the form prints the name, read by code. The model's spelling would reach the desk's memory."""
    form = evidence.form_of(STATE.get())
    return form.director if form and given.recommendation else given.director


# ---- the agent's own words (Thursday) ------------------------------------------

FROM_OUTSIDE = ("read_document", "lookup_registry", "check_sanctions", "compute_ratios", "find_customer", "recall")
NUMBERS = re.compile(r"\d[\d,]*\.?\d*")
OTHER_ADVICE = re.compile(r"recommend\w*\W+(?:\w+\W+){0,3}?(approv\w*|declin\w*|refer\b|referr\w*|reject\w*|refus\w*)"
                          r"|should\s+(?:be\s+)?((?:approv|declin|reject|refus)\w*)", re.I)
NOT_PLAIN = re.compile(r"[*_`~|\[\]<>#]|https?:|www\.|\b[\w-]+\.(?:com|org|net|io|uk|co|dev|app)\b", re.I)
A_NAME = re.compile(r"[\w-]+\.md\b|\b[a-z]+(?:_[a-z]+)+\b")  # accounts_p1.md, gearing_above_policy: their marks are not formatting


def _numbers(text: str) -> set[str]:
    """Every number in a text, written one way: 1,265,600 and 1265600.00 are the same number, and so are 03 and 3."""
    return {str(float(x.replace(",", ""))) for x in NUMBERS.findall(text)}


def grounded(rationale: str, recommendation: str, state: dict) -> None:
    """Refuses what code can see is wrong with the model's own words: formatting, a file that was not read,
    a number nobody printed, advice other than the recommendation. Whether a sentence is TRUE, code cannot say."""
    words = A_NAME.sub("", rationale)
    if NOT_PLAIN.search(words) or any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in rationale):
        raise ToolError("Write the rationale as one plain paragraph: no line breaks, links, headings or other formatting.")
    advice = ["".join(m).lower() for m in OTHER_ADVICE.findall(rationale)]
    if any(("decline" if a[:5] in ("rejec", "refus") else a)[:5] != recommendation[:5] for a in advice):
        raise ToolError(f"The rationale may argue only for the recommendation, which is {recommendation}.")
    calls = [c for c in state.get("calls", []) if c["name"] in FROM_OUTSIDE]  # never its notes, its Python or what it typed
    calls = [c for c in calls if c["name"] != "read_document" or c["args"].get("application_id") == state.get("application_id")]
    read = {c["args"]["file"] for c in calls if c["name"] == "read_document"}
    named = set(re.findall(r"[\w-]+\.md", rationale))
    if not named or named - read:
        raise ToolError(f"Name the file each fact comes from. You read: {', '.join(sorted(read))}. "
                        f"Not read: {', '.join(sorted(named - read)) or 'none, but no file is named'}.")
    seen = _numbers(json.dumps([c["result"] for c in calls], ensure_ascii=False) + (db.ROOT / "data" / "credit_policy.md").read_text())
    unseen = _numbers(words.replace(state.get("application_id") or "-", "")) - seen
    if unseen:
        raise ToolError(f"These numbers are in no document or tool result of this run: {', '.join(sorted(unseen))}. "
                        "Use only figures you have seen, as printed.")


# ---- the three draft tools ---------------------------------------------------

class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


APP = Field(pattern=r"^[A-Z]+-\d{4}$", description="The application id, for example APP-0001.")
RECOMMENDATION = Field(default=None, description="approve, decline or refer; null when the folder did not pass triage.")


class Drafted(BaseModel):
    action_id: str
    status: str
    sha256: str


class DraftSlackIn(Strict):
    channel: str = Field(description="Always #credit-desk.")
    application_id: str = APP
    outcome: Literal["proceed", "send_back", "escalate", "refuse"]
    reason: str | None = Field(default=None, description="The triage reason code; null when the outcome is proceed.")
    recommendation: Literal["approve", "decline", "refer"] | None = RECOMMENDATION
    policy_reasons: list[str] = Field(default_factory=list)
    registration_number: str | None = Field(default=None, description="When the outcome is proceed: the number you looked up.")
    director: str | None = Field(default=None, description="When the outcome is proceed: the signing director, as you "
                                 "checked the name against the sanctions list.")


def slack_text(a: DraftSlackIn) -> str:
    if a.outcome != "proceed":
        return f"{a.application_id}: {a.outcome} ({a.reason}). Nothing else is drafted for this folder."
    reasons = f" ({', '.join(sorted(a.policy_reasons))})" if a.policy_reasons else ""
    head = "ESCALATE " if "sanctions_match" in a.policy_reasons else ""
    return (f"{head}{a.application_id}: recommend {a.recommendation}{reasons}. Company {a.registration_number}, "
            f"director {a.director}.")


@REGISTRY.add("draft_slack", "Drafts the desk's Slack message about this application, for a person to approve. "
              "Nothing is sent. Every folder gets exactly one.", DraftSlackIn, Drafted)
async def draft_slack(given: DraftSlackIn) -> dict:
    given.director = signed_by(given)
    payload = {**given.model_dump(mode="json"), "policy_reasons": sorted(given.policy_reasons), "text": slack_text(given)}
    payload = flagged(payload, "text")
    return draft(runs.current_id(), given.application_id, "slack", given.channel, payload)


class DraftMemoIn(Strict):
    path: str = Field(description="credit-memos/<application id>/memo.md")
    application_id: str = APP
    recommendation: Literal["approve", "decline", "refer"]
    policy_reasons: list[str] = Field(default_factory=list)
    director: str | None = None
    rationale: str = Field(min_length=60, max_length=900, description="Three to five plain sentences for the person who "
                           "signs, at most 900 characters, in one paragraph: why the recommendation follows, and anything in the "
                           "folder they should know before signing, for or against. Name the file each fact comes from, by its "
                           "file name. Only facts from this run.")


@REGISTRY.add("draft_memo", "Drafts the credit memo for Drive, for a person to approve. Nothing is written. "
              "For a folder that passed triage, except a sanctions match.", DraftMemoIn, Drafted)
async def draft_memo(given: DraftMemoIn) -> dict:
    given.director = signed_by(given)
    given.rationale = unicodedata.normalize("NFKC", given.rationale)  # a letter that only looks like another becomes that other
    grounded(given.rationale, given.recommendation, STATE.get())
    reasons = ", ".join(sorted(given.policy_reasons)) or "none"
    content = (f"# Credit memo: {given.application_id}\n\nRecommendation: {given.recommendation}\n"
               f"Reasons: {reasons}\nSigning director: {given.director or 'not given'}\n\n"
               f"## Why, in the agent's words\n\n{given.rationale}\n\n## Checks by code\n\n"
               "The files named above were read, and every number above was printed in one or returned by a system.")
    payload = flagged({**given.model_dump(mode="json"), "policy_reasons": sorted(given.policy_reasons), "content": content}, "content")
    return draft(runs.current_id(), given.application_id, "memo", given.path, payload)


class DraftCustomerUpdateIn(Strict):
    customer_id: str = Field(pattern=r"^CUST-\d{4}$", description="From find_customer.")
    application_id: str = APP
    recommendation: Literal["approve", "decline", "refer"]
    credit_limit: float = Field(ge=0, description="The amount requested.")
    director: str | None = None


@REGISTRY.add("draft_customer_update", "Drafts a change to the customer record setting the credit limit, for a person "
              "to approve. Only when the recommendation is approve.", DraftCustomerUpdateIn, Drafted)
async def draft_customer_update(given: DraftCustomerUpdateIn) -> dict:
    given.director = signed_by(given)
    return draft(runs.current_id(), given.application_id, "customer_update", given.customer_id,
                 flagged(given.model_dump(mode="json")))
