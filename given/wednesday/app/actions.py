"""Drafts: what the agent would like to happen, written down for a person to approve.

Drafting sends nothing. A draft is a row in the actions table holding the exact JSON that
would be sent, and its sha256. The three draft tools are registered on the agent's registry;
the text of each draft is written here, in code, from the fields the model chose, so a person
approves wording that code wrote.

A run drafts each kind at most once: the table has a unique key on (run_id, kind). Drafting
again replaces a draft that is still awaiting approval and returns it, and never touches one
that was approved, sent back, rejected or sent. So a resumed run cannot draft twice.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app import audit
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
    payload = {**given.model_dump(mode="json"), "policy_reasons": sorted(given.policy_reasons), "text": slack_text(given)}
    return draft(runs.current_id(), given.application_id, "slack", given.channel, payload)


class DraftMemoIn(Strict):
    path: str = Field(description="credit-memos/<application id>/memo.md")
    application_id: str = APP
    recommendation: Literal["approve", "decline", "refer"]
    policy_reasons: list[str] = Field(default_factory=list)
    director: str | None = None


@REGISTRY.add("draft_memo", "Drafts the credit memo for Drive, for a person to approve. Nothing is written. "
              "For a folder that passed triage, except a sanctions match.", DraftMemoIn, Drafted)
async def draft_memo(given: DraftMemoIn) -> dict:
    reasons = ", ".join(sorted(given.policy_reasons)) or "none"
    content = (f"# Credit memo: {given.application_id}\n\nRecommendation: {given.recommendation}\n"
               f"Reasons: {reasons}\nSigning director: {given.director or 'not given'}\n")
    payload = {**given.model_dump(mode="json"), "policy_reasons": sorted(given.policy_reasons), "content": content}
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
    return draft(runs.current_id(), given.application_id, "customer_update", given.customer_id, given.model_dump(mode="json"))
