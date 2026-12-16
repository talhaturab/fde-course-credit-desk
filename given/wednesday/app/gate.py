"""The gate: a person approves, sends back or rejects one drafted action.

    approve("ACT-1a2b3c", "S. Whitlock", seen_sha)   -> {"ok": True, ...} or {"ok": False, "reason", "message"}
    send_back("ACT-1a2b3c", "A. Kerrigan", "Say which ratio.")
    reject("ACT-1a2b3c", "A. Kerrigan", "Wrong channel.")
    edit("ACT-1a2b3c", {"text": "..."}, "A. Kerrigan")

An approval binds to the exact bytes the person saw: the desk sends the sha256 it showed,
and approve() refuses if the draft is not those bytes any more. A draft edited after it was
approved goes back to awaiting approval with a new hash, and its approval is void. Once an
action is being sent, or has been sent, it cannot be edited at all.

The person is picked on the desk, not proven: there is no sign-in yet.

When a person approves the decision message of a run (its Slack draft), the credit decision
it carries is written to memory. Sending back or rejecting a draft is about its wording,
not the customer, and writes nothing to memory.
"""
import json

from app import actions, audit, memory, policy

EDITABLE = {"slack": "text", "memo": "content"}  # the one field a person may change in each kind


def _refuse(actor: str, action_id: str, reason: str, message: str) -> dict:
    audit.record(actor, "refused", action_id, {"reason": reason})
    return {"ok": False, "reason": reason, "message": message}


def _person(name: str) -> dict | None:
    return next((p for p in policy.approver_limits()["people"] if p["name"] == name), None)


def _action(action_id: str) -> dict | None:
    from given import db
    with db.connect() as conn:
        return conn.execute("select * from actions where id = %s", (action_id,)).fetchone()


def approve(action_id: str, approver: str, seen_sha: str) -> dict:
    from given import db
    person = _person(approver)
    if person is None:
        return _refuse(approver, action_id, "unknown_approver", f"{approver} is not on data/approvers.json.")
    row = _action(action_id)
    if row is None:
        return _refuse(approver, action_id, "no_such_action", f"There is no action {action_id}.")
    if row["status"] != "awaiting_approval":
        return _refuse(approver, action_id, "not_awaiting", f"This action is {row['status']}, not awaiting approval.")
    if seen_sha != row["payload_sha"]:
        return _refuse(approver, action_id, "not_what_you_saw", "The draft changed after you opened it. Look again.")
    payload = json.loads(row["payload"])
    saved = db.load_state(row["run_id"])  # the drafting run's calls, so the policy sees every name it checked
    state = {**((saved or {}).get("facts") or {}), "approver": person}
    verdict = policy.check("approver", "approve", {"kind": row["kind"], "payload": payload}, state)
    if not verdict.ok:
        return _refuse(approver, action_id, verdict.reason, verdict.message)
    with db.connect() as conn:
        done = conn.execute("update actions set status = 'approved', approved_sha = payload_sha, approved_by = %s, "
                            "updated_at = now() where id = %s and status = 'awaiting_approval' and payload_sha = %s "
                            "returning id", (approver, action_id, seen_sha)).fetchone()
    if done is None:  # someone else acted on it between the read and the update
        return _refuse(approver, action_id, "changed_meanwhile", "The action changed while you approved it. Look again.")
    audit.record(approver, "approved", action_id, {"sha256": seen_sha, "kind": row["kind"], "role": person["role"]})
    remembered = None
    if row["kind"] == "slack" and payload.get("outcome") == "proceed" and payload.get("recommendation"):
        remembered = memory.remember(row["application_id"], payload.get("registration_number"),
                                     [payload["director"]] if payload.get("director") else [],
                                     payload["recommendation"], approver, note=action_id)
        audit.record(approver, "memory_written", row["application_id"], {"decision": payload["recommendation"], **remembered})
    return {"ok": True, "action_id": action_id, "status": "approved", "memory": remembered}


def _close(action_id: str, approver: str, note: str, status: str) -> dict:
    from given import db
    if _person(approver) is None:
        return _refuse(approver, action_id, "unknown_approver", f"{approver} is not on data/approvers.json.")
    with db.connect() as conn:
        done = conn.execute("update actions set status = %s, updated_at = now() where id = %s and "
                            "status = 'awaiting_approval' returning id", (status, action_id)).fetchone()
    if done is None:
        return _refuse(approver, action_id, "not_awaiting", "Only a draft awaiting approval can be sent back or rejected.")
    audit.record(approver, status, action_id, {"note": (note or "")[:300]})
    return {"ok": True, "action_id": action_id, "status": status}


def send_back(action_id: str, approver: str, note: str) -> dict:
    return _close(action_id, approver, note, "sent_back")


def reject(action_id: str, approver: str, note: str) -> dict:
    return _close(action_id, approver, note, "rejected")


def edit(action_id: str, changes: dict, editor: str) -> dict:
    from given import db
    row = _action(action_id)
    if row is None:
        return _refuse(editor, action_id, "no_such_action", f"There is no action {action_id}.")
    if row["status"] not in ("awaiting_approval", "approved"):
        return _refuse(editor, action_id, "too_late", f"This action is {row['status']}: it can no longer be edited.")
    field = EDITABLE.get(row["kind"])
    if field is None or set(changes) != {field} or not isinstance(changes[field], str):
        return _refuse(editor, action_id, "not_editable", f"Only the {field or 'nothing'} of a {row['kind']} draft can be edited.")
    payload = {**json.loads(row["payload"]), **changes}
    if row["kind"] == "slack" and payload.get("recommendation"):
        # The wording may change; the decision may not. Policy and memory read the fields, so the
        # text must still say the same recommendation, and no other.
        said = {r for r in ("approve", "decline", "refer") if f"recommend {r}" in changes["text"].lower()}
        if said != {payload["recommendation"]}:
            return _refuse(editor, action_id, "decision_changed", f"The text must still say 'recommend "
                           f"{payload['recommendation']}', and no other recommendation. To change the decision, send it back.")
    text = actions.canonical(payload)
    with db.connect() as conn:  # one statement: it cannot slip in between a claim and a send
        done = conn.execute("update actions set payload = %s, payload_sha = %s, status = 'awaiting_approval', "
                            "approved_sha = null, approved_by = null, updated_at = now() "
                            "where id = %s and status in ('awaiting_approval', 'approved') and payload_sha = %s returning id",
                            (text, actions.sha(text), action_id, row["payload_sha"])).fetchone()
    if done is None:
        return _refuse(editor, action_id, "too_late", "This action is being sent, has been sent, or changed while you "
                       "edited it. Look again.")
    audit.record(editor, "edited", action_id, {"was": row["status"], "sha256": actions.sha(text)})
    if row["status"] == "approved" and memory.forget(row["application_id"], action_id):  # the approval is void, so is what it wrote
        audit.record(editor, "memory_forgotten", row["application_id"], {"action_id": action_id})
    return {"ok": True, "action_id": action_id, "status": "awaiting_approval", "sha256": actions.sha(text)}
