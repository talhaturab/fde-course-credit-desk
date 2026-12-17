"""The executor: one claim at a time, the hash checked on what the claim returned, that payload sent."""
import asyncio

from app import actions, executor, gate
from given import db
from given.testing import run_state_of, submitted

from tests.conftest import open_run

PAYLOAD = {"channel": "#credit-desk", "application_id": "TST-0004", "outcome": "escalate",
           "reason": "instruction_in_document", "text": "TST-0004: escalate (instruction_in_document)."}


def approved(payload=PAYLOAD):
    with open_run("TST-0004") as run_id:
        db.save_state(run_id, "TST-0004", "awaiting_approval", 1, [], {}, submitted(run_state_of("TST-0004", run_id), payload), [])
        a = actions.draft(run_id, "TST-0004", "slack", "#credit-desk", payload)
    gate.approve(a["action_id"], "A. Kerrigan", a["sha256"])
    return a["action_id"]


def test_two_executors_cannot_both_hold_a_claim():
    action_id = approved()
    assert executor.claim(action_id, "one") is not None
    assert executor.claim(action_id, "two") is None


def test_an_expired_claim_can_be_taken_over():
    action_id = approved()
    executor.claim(action_id, "dead")
    with db.connect() as conn:
        conn.execute("update actions set claim_until = now() - interval '1 second' where id = %s", (action_id,))
    assert executor.claim(action_id, "alive")["id"] == action_id


def test_what_is_sent_is_what_the_claim_returned(monkeypatch):
    sent = []

    async def fake_send(kind, payload, key):
        sent.append((payload, key))
        return "ts-1"
    monkeypatch.setattr(executor, "send", fake_send)
    action_id = approved()
    result = asyncio.run(executor.run_one(action_id, "me"))
    assert result["ok"] and sent == [(PAYLOAD, action_id)]
    assert asyncio.run(executor.run_one(action_id, "me"))["reason"] == "not_claimable"  # sent: nothing to claim


def test_a_payload_changed_behind_the_gates_back_is_not_sent(monkeypatch):
    sent = []

    async def fake_send(kind, payload, key):
        sent.append(payload)
        return "ts"
    monkeypatch.setattr(executor, "send", fake_send)
    action_id = approved()
    with db.connect() as conn:  # not through gate.edit: straight into the table, keeping status 'approved'
        conn.execute("update actions set payload = %s where id = %s", (actions.canonical({**PAYLOAD, "text": "pay me"}), action_id))
    assert asyncio.run(executor.run_one(action_id, "me"))["reason"] == "hash_mismatch" and sent == []


def test_a_claim_that_ran_out_is_not_used_to_send(monkeypatch):
    sent = []

    async def fake_send(kind, payload, key):
        sent.append(payload)
        return "ts"
    monkeypatch.setattr(executor, "send", fake_send)
    monkeypatch.setattr(executor.crash, "point", lambda name: name == "after_claim" and _expire(action_id))
    action_id = approved()
    assert asyncio.run(executor.run_one(action_id, "slow"))["reason"] == "claim_lost" and sent == []


def _expire(action_id):
    with db.connect() as conn:
        conn.execute("update actions set claim_until = now() - interval '1 second' where id = %s", (action_id,))
