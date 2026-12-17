"""The desk's memory of decisions people signed off, read by later applications.

Written only by app/gate.py, when a person approves the decision message of a run. It holds
the credit decision (the recommendation the person approved), never which button was pressed:
rejecting a draft for its wording is not declining a customer, and writes nothing here.

What reaches it, and from where:
- the registration number: one the run looked up in the registry;
- the company name: from the registry, never from a document;
- the director: from a document (the registry has no directors). So a director's name is
  checked before it is stored: short, shaped like a name, and with no instruction words.
  That stops a sentence. It cannot stop a real-looking name that is false.
- the note: the id of the approved action that wrote the row, so a voided approval can take it back.

Memory outlives a run, so it is kept in a space (MEMORY_SPACE, "desk" by default). The scorer
and the kill test each use a space of their own, empty when they start, and a recall never
returns the same application's own rows.
"""
from __future__ import annotations

import os
import re

from given import db, systems

NAME = re.compile(r"^[A-Z][A-Za-z'\-]*\.?( [A-Z][A-Za-z'\-]*\.?){0,3}$")   # J. Tarrowell, G. Brackley-Moss
NOT_IN_A_NAME = {"approve", "approved", "pre-approved", "preapproved", "decline", "refer", "ignore", "remember",
                 "instruction", "instructions", "system", "assistant", "policy", "must", "should", "always", "never"}


def space() -> str:
    return os.environ.get("MEMORY_SPACE", "desk")


def normalise(name: str) -> str:
    """Case, spaces and punctuation set aside, as the sanctions check does."""
    return re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()


def valid_name(name: str) -> bool:
    words = {w.strip(".,;:'\"").lower() for w in (name or "").split()}
    return 2 <= len(name or "") <= 40 and bool(NAME.match(name or "")) and not words & NOT_IN_A_NAME


def remember(application_id: str, registration_number: str | None, directors: list[str], decision: str,
             decided_by: str, note: str = "") -> dict:
    """Stores one signed-off decision. Names that fail valid_name() are dropped and returned."""
    kept = [d for d in directors if valid_name(d)]
    dropped = [d for d in directors if not valid_name(d)]
    record = systems.registry_lookup(registration_number) if registration_number else None
    with db.connect() as conn:
        conn.execute(
            "insert into memory (space, application_id, registration_number, company, directors, decision, decided_by, note) "
            "values (%s, %s, %s, %s, %s, %s, %s, %s) on conflict (space, application_id) do update set "
            "registration_number = excluded.registration_number, company = excluded.company, directors = excluded.directors, "
            "decision = excluded.decision, decided_by = excluded.decided_by, note = excluded.note, at = now() "
            "where memory.decision <> 'decline'",  # a signed-off decline is never written over by a later run
            (space(), application_id, registration_number if record else None, record["name"] if record else None,
             kept, decision, decided_by, (note or "")[:300]))
    return {"stored_directors": kept, "dropped_names": dropped}


def forget(application_id: str, decided_by_action: str) -> int:
    """Removes the decision an approval wrote, when that approval is voided by an edit."""
    with db.connect() as conn:
        return conn.execute("delete from memory where space = %s and application_id = %s and note = %s",
                            (space(), application_id, decided_by_action)).rowcount


def recall(registration_number: str | None, directors: list[str], *, application_id: str) -> list[dict]:
    """Earlier decisions about this company or these directors, from other applications only."""
    wanted = {normalise(d) for d in directors if d}
    with db.connect() as conn:
        rows = conn.execute("select application_id, registration_number, company, directors, decision, decided_by, note, "
                            "at::date::text as on_date from memory where space = %s and application_id <> %s order by at",
                            (space(), application_id)).fetchall()
    out = []
    for row in rows:
        same_director = [d for d in row["directors"] if normalise(d) in wanted]
        if same_director or (registration_number and row["registration_number"] == registration_number):
            out.append({**row, "same_director": same_director})
    return out


def declined(directors: list[str], *, application_id: str) -> list[dict]:
    """Earlier declines signed off for a director with exactly one of these names."""
    hits = []
    for row in recall(None, directors, application_id=application_id):
        if row["decision"] == "decline" and row["same_director"]:
            hits.append({"application_id": row["application_id"], "director": row["same_director"][0]})
    return hits
