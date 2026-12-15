"""Triage 2 and 4: the fixed route. Classify every document at once, send each to
its handler, then decide in code."""
import asyncio

from given.monday.triage import checks
from given.monday.triage.classify import classify
from given.monday.triage.route import route
from given import db, runs


async def one_document(doc: db.Document) -> dict:
    found = await classify(doc.name, doc.text)
    details = await route(found.doc_type, doc.name, doc.text)
    return {"file": doc.name, "type": found.doc_type, "registration_number": found.registration_number,
            "period_end": found.period_end, "instruction_to_reader": found.instruction_to_reader,
            "details": details}


async def triage(application_id: str) -> dict:
    documents = await asyncio.gather(*(one_document(d) for d in db.documents(application_id)))
    outcome, reason = checks.decide(documents)
    runs.note("decide", {"outcome": outcome, "reason": reason})
    return {"documents": [{"file": d["file"], "type": d["type"]} for d in documents],
            "outcome": outcome, "reason": reason}
