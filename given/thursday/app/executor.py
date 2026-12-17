"""The executor: the only code that sends anything, and it sends only approved actions.

    await run_pending("executor-1")      # every approved action, once each

For each action it:
1. claims it, in one UPDATE that records who holds the claim and until when. A claim is taken
   only from 'approved', or from 'sending' once the earlier claim has expired, so two live
   executors cannot both hold it;
2. checks the sha256 of the payload the claim returned against the approved hash, and sends
   that same payload, so an edit cannot slip in between the check and the send;
3. asks the policy, as the executor;
4. sends it with the action's id as the idempotency key;
5. just before sending, renews the claim, and gives up if it has run out (claim_lost);
6. marks it sent, only if it still holds the claim.

What is still possible: if the process dies after the send and before the mark, the claim
expires and a resume sends again. A receiver that honours the key answers with the first
result. A receiver that does not (use_key=False here) gets the message twice.
"""
import json
import os
import socket
import uuid

from app import actions, audit, policy
from app.agent import mcp_tools
from given import crash, db
from given.fakes import client

LEASE_SECONDS = int(os.environ.get("CLAIM_SECONDS", "60"))  # longer than any send can take
TOOL = {"slack": "send_slack", "memo": "put_memo", "customer_update": "set_credit_limit"}


def executor_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:4]}"


def claim(action_id: str, me: str) -> dict | None:
    with db.connect() as conn:
        return conn.execute(
            "update actions set status = 'sending', claimed_by = %s, claim_until = now() + make_interval(secs => %s), "
            "attempts = attempts + 1, updated_at = now() where id = %s and (status = 'approved' or "
            "(status = 'sending' and claim_until < now())) returning id, kind, payload, approved_sha, application_id",
            (me, LEASE_SECONDS, action_id)).fetchone()


async def send(kind: str, payload: dict, key: str | None) -> str:
    """Sends one payload; returns the receiver's id for what it did."""
    if kind == "slack":
        return client.post_message(payload["channel"], payload["text"], key)["ts"]
    if kind == "memo":
        out = client.put_file(payload["path"], payload["content"], key)
        return f"{out['path']}@{out['version']}"
    if kind == "customer_update":
        async with mcp_tools.customers() as customers:
            out = mcp_tools.result_of(await customers.call_tool("set_credit_limit", {
                "customer_id": payload["customer_id"], "credit_limit": payload["credit_limit"], "idempotency_key": key}))
        return f"{out['customer_id']}#{out['version']}"
    raise ValueError(f"unknown kind {kind}")


async def run_one(action_id: str, me: str, *, use_key: bool = True) -> dict:
    row = claim(action_id, me)
    if row is None:
        return {"action_id": action_id, "ok": False, "reason": "not_claimable"}
    crash.point("after_claim")
    if actions.sha(row["payload"]) != row["approved_sha"]:
        with db.connect() as conn:
            conn.execute("update actions set status = 'awaiting_approval', approved_sha = null, approved_by = null, "
                         "claimed_by = null, claim_until = null where id = %s and claimed_by = %s", (action_id, me))
        audit.record("executor", "hash_mismatch", action_id, {"by": me})
        return {"action_id": action_id, "ok": False, "reason": "hash_mismatch"}
    payload = json.loads(row["payload"])  # the very text that was hashed
    verdict = policy.check("executor", TOOL[row["kind"]], payload, {})
    if not verdict.ok:
        with db.connect() as conn:
            conn.execute("update actions set status = 'refused', claimed_by = null where id = %s and claimed_by = %s",
                         (action_id, me))
        audit.record("executor", "policy_refused", action_id, {"reason": verdict.reason})
        return {"action_id": action_id, "ok": False, "reason": verdict.reason}
    with db.connect() as conn:  # still mine? A claim that ran out may already be another executor's
        still = conn.execute("update actions set claim_until = now() + make_interval(secs => %s) where id = %s "
                             "and claimed_by = %s and claim_until > now() returning id", (LEASE_SECONDS, action_id, me)).fetchone()
    if still is None:
        audit.record("executor", "claim_lost", action_id, {"by": me})
        return {"action_id": action_id, "ok": False, "reason": "claim_lost"}
    try:
        external = await send(row["kind"], payload, action_id if use_key else None)
    except Exception as err:  # not sent, or not known to be: give the claim back so a later run tries again
        with db.connect() as conn:
            conn.execute("update actions set status = 'approved', claimed_by = null, claim_until = null "
                         "where id = %s and claimed_by = %s", (action_id, me))
        audit.record("executor", "send_failed", action_id, {"error": str(err)[:200]})
        return {"action_id": action_id, "ok": False, "reason": "send_failed"}
    crash.point("after_send")
    with db.connect() as conn:
        marked = conn.execute("update actions set status = 'sent', external_id = %s, claim_until = null, "
                              "updated_at = now() where id = %s and claimed_by = %s returning id",
                              (external, action_id, me)).fetchone()
    crash.point("after_mark")
    audit.record("executor", "sent" if marked else "sent_claim_lost", action_id, {"external_id": external, "by": me})
    return {"action_id": action_id, "ok": bool(marked), "external_id": external}


async def run_pending(me: str | None = None, *, use_key: bool = True, run_id: str | None = None) -> list[dict]:
    me = me or executor_id()
    with db.connect() as conn:
        ids = [r["id"] for r in conn.execute(
            "select id from actions where (status = 'approved' or (status = 'sending' and claim_until < now())) "
            "and (%s::text is null or run_id = %s) order by created_at, id", (run_id, run_id))]
    return [await run_one(i, me, use_key=use_key) for i in ids]
