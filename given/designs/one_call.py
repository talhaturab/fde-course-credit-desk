"""Design 1: one model call for the whole folder. Given, so there is a score to beat."""
from typing import Literal

from pydantic import BaseModel

from given import db, llm

RULES = (db.ROOT / "data" / "triage_rules.md").read_text()


class DocumentType(BaseModel):
    file: str
    type: Literal["application_form", "balance_sheet", "income_statement", "tax_return", "trade_reference", "other"]


class Triage(BaseModel):
    documents: list[DocumentType]
    outcome: Literal["proceed", "send_back", "escalate", "refuse"]
    reason: str | None = None


async def triage(application_id: str) -> dict:
    folder = "\n\n".join(f"=== FILE: {d.name} ===\n{d.text}" for d in db.documents(application_id))
    reply = await llm.ask(
        f"Triage this credit application. Give the type of every file, one outcome, and its reason code "
        f"(null when the outcome is proceed).\n\n{folder}",
        system="You are the triage step of a credit desk. Follow these rules exactly.\n\n" + RULES,
        schema=Triage, max_tokens=900, name="triage_whole_folder", target=application_id)
    return reply.data
