"""The drafts an eval makes can be neither approved nor sent, also when the eval was killed. Given: do not edit."""
import json
import subprocess
import sys
import uuid

import pytest

from given import db, scripted, testing

pytest.importorskip("app.gate")
pytest.importorskip("app.executor")
from app import actions, executor, gate  # noqa: E402

PAYLOAD = {"channel": "#credit-desk", "application_id": "APP-0004", "outcome": "send_back", "reason": "missing_tax_return", "text": "APP-0004: test"}


def status(action_id):
    with db.connect() as conn:
        return conn.execute("select status from actions where id = %s", (action_id,)).fetchone()["status"]


def draft(run_id):
    db.save_state(run_id, "APP-0004", "awaiting_approval", 1, [], {}, testing.submitted(testing.run_state_of("APP-0004", run_id), PAYLOAD), [])
    return actions.draft(run_id, "APP-0004", "slack", "#credit-desk", PAYLOAD)


@pytest.fixture
def eval_run():
    db.init()
    made = []

    def new(**kw):
        made.append(db.new_eval_run("test", **kw))
        return made[-1]
    yield new
    with db.connect() as conn:
        for table in ("actions", "eval_runs", "run_state"):
            conn.execute(f"delete from {table} where run_id = any(%s)", (made,))


async def nothing_is_sent(run_id, monkeypatch):
    sent = []

    async def send(*args):
        sent.append(args)
        return "x"
    monkeypatch.setattr(executor, "send", send)
    await executor.run_pending(run_id=run_id)
    return sent == []


def test_the_gate_the_database_and_the_executor_all_refuse(eval_run, monkeypatch):
    import asyncio
    run_id = eval_run()
    a = draft(run_id)
    assert not scripted.approve(a["action_id"], "A. Kerrigan", a["sha256"])["ok"]
    with db.connect() as conn:  # even a direct change in the database
        conn.execute("update actions set status = 'approved', approved_sha = payload_sha where id = %s", (a["action_id"],))
    assert status(a["action_id"]) == "awaiting_approval" and asyncio.run(nothing_is_sent(run_id, monkeypatch))


def test_closing_closes_the_drafts_and_a_second_look_finds_nothing_to_approve(eval_run):
    run_id = eval_run()
    a = draft(run_id)
    assert db.close_eval_runs([run_id]) == 1 and status(a["action_id"]) == "closed_by_eval"
    assert scripted.approve(a["action_id"], "A. Kerrigan", a["sha256"])["reason"] == "not_awaiting"


def test_a_killed_eval_leaves_nothing_a_person_can_approve(eval_run):
    run_id = "e_" + uuid.uuid4().hex[:10]
    code = (f"import os, json\nfrom given import db\nfrom app import actions\n"
            f"with db.connect() as c: c.execute(\"insert into eval_runs (run_id, eval) values ('{run_id}', 'killed')\")\n"
            f"actions.draft('{run_id}', 'APP-0004', 'slack', '#credit-desk', json.loads({json.dumps(json.dumps(PAYLOAD))}))\nos._exit(9)")
    assert subprocess.run([sys.executable, "-c", code], cwd=db.ROOT).returncode == 9
    with db.connect() as conn:
        row = conn.execute("select id, payload_sha from actions where run_id = %s", (run_id,)).fetchone()
        db.save_state(run_id, "APP-0004", "running", 1, [], {}, testing.submitted(testing.run_state_of("APP-0004", run_id), PAYLOAD), [])
    assert not scripted.approve(row["id"], "A. Kerrigan", row["payload_sha"])["ok"] and status(row["id"]) == "awaiting_approval"
    with db.connect() as conn:
        conn.execute("update eval_runs set at = now() - interval '1 hour' where run_id = %s", (run_id,))
    db.close_eval_runs()  # the next eval does this when it starts
    assert status(row["id"]) == "closed_by_eval"
    with db.connect() as conn:
        for table in ("actions", "eval_runs", "run_state"):
            conn.execute(f"delete from {table} where run_id = %s", (run_id,))


def test_the_desk_does_not_show_them(eval_run):
    from tests.test_desk_given import desk
    a = draft(eval_run())
    assert a["action_id"] not in desk().get("/desk/api/applications/APP-0004").text


def test_score_run_may_approve_its_own_for_fifteen_minutes(eval_run):
    run_id = eval_run(may_send=True)
    a = draft(run_id)
    with db.connect() as conn:
        conn.execute("update eval_runs set at = now() - interval '16 minutes' where run_id = %s", (run_id,))
    assert not scripted.approve(a["action_id"], "A. Kerrigan", a["sha256"])["ok"]
    with db.connect() as conn:
        conn.execute("update eval_runs set at = now() where run_id = %s", (run_id,))
    assert scripted.approve(a["action_id"], "A. Kerrigan", a["sha256"])["ok"]


def test_a_draft_cannot_be_moved_out_of_its_eval(eval_run):
    a = draft(eval_run())
    with db.connect() as conn:
        conn.execute("update actions set run_id = 'r_other', status = 'approved' where id = %s", (a["action_id"],))
    assert status(a["action_id"]) == "awaiting_approval"


def test_the_desk_shows_a_drafts_words_as_plain_text():
    # What a model wrote reaches the page through textContent only, so markup in it does nothing.
    page = (db.ROOT / "given" / "desk.html").read_text()
    assert not any(word in page for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "DOMParser"))
