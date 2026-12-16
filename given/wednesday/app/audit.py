"""The audit log: one row for every decision, by whom, about what.

    record("agent", "policy_refused", "APP-0001", {"tool": "draft_memo", "reason": "path_not_allowed"})

Rows are only ever added. Nothing in the desk updates or deletes one.
"""
import json

from given import db


def record(actor: str, event: str, subject: str, detail: dict | None = None) -> None:
    with db.connect() as conn:
        conn.execute("insert into audit (actor, event, subject, detail) values (%s, %s, %s, %s)",
                     (actor, event, subject, json.dumps(detail or {}, default=str)))


def rows(subject: str) -> list[dict]:
    with db.connect() as conn:
        return conn.execute("select at, actor, event, subject, detail from audit where subject = %s order by id",
                            (subject,)).fetchall()
