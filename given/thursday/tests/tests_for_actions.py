"""Drafting is idempotent in the database: one draft of each kind per run."""
from app import actions
from given import db

from tests.conftest import open_run


def test_drafting_twice_keeps_one_row_and_one_id():
    with open_run() as run_id:
        first = actions.draft(run_id, "TST-0001", "slack", "#credit-desk", {"text": "one"})
        again = actions.draft(run_id, "TST-0001", "slack", "#credit-desk", {"text": "two"})
    assert first["action_id"] == again["action_id"] and first["sha256"] != again["sha256"]
    with db.connect() as conn:
        assert conn.execute("select count(*) as n from actions where run_id = %s", (run_id,)).fetchone()["n"] == 1


def test_a_draft_a_person_acted_on_is_never_changed_by_drafting_again():
    with open_run() as run_id:
        first = actions.draft(run_id, "TST-0001", "slack", "#credit-desk", {"text": "one"})
        with db.connect() as conn:
            conn.execute("update actions set status = 'approved', approved_sha = payload_sha where id = %s",
                         (first["action_id"],))
        again = actions.draft(run_id, "TST-0001", "slack", "#credit-desk", {"text": "changed"})
    assert again == {"action_id": first["action_id"], "status": "approved", "sha256": first["sha256"]}
