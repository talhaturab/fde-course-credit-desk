"""The reviewer's desk: a screen over the database. Given: do not edit.

From Wednesday it shows each application's drafted actions, with the hash of each, and has
three buttons: Approve, Send back and Reject. The buttons call your app/gate.py.

The buttons are the first routes in the desk that change anything, so they are guarded.
Any web page open in your browser can send a request to 127.0.0.1. A write route here
therefore takes only JSON (which a page on another site cannot send without asking first),
and refuses a request whose Origin or Host is not this desk.

From Thursday it shows the flag a draft carries, and it leaves out the drafts an eval made.

From Friday a person signs an approval on the sign-in service's own page (given/signin.py), and this desk
only learns that a signature exists. Send back and Reject still take the picked name: they send nothing.
"""
import importlib
import json
import os
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse

from given import db

HOSTS = {"localhost", "127.0.0.1"}


def this_host_only(request: Request) -> None:
    """Refuses any request addressed to another name, so a page that rebinds its own name to
    127.0.0.1 (DNS rebinding) cannot read the desk."""
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
    if host not in HOSTS:
        raise HTTPException(403, f"Host {host!r} is not this desk.")


router = APIRouter(prefix="/desk", include_in_schema=False, dependencies=[Depends(this_host_only)])
PAGE = Path(__file__).with_name("desk.html")


def same_desk_only(request: Request) -> None:
    """Refuses a write that a page on another site could have sent."""
    this_host_only(request)
    origin = request.headers.get("origin")
    port = os.environ.get("APP_PORT", "8080")
    if origin is not None and origin not in {f"http://localhost:{port}", f"http://127.0.0.1:{port}"}:
        raise HTTPException(403, f"A request from {origin} is refused.")
    if not (request.headers.get("content-type") or "").startswith("application/json"):
        raise HTTPException(415, "Send JSON (Content-Type: application/json).")


@router.get("", response_class=HTMLResponse)
def page() -> str:
    return PAGE.read_text()


@router.get("/api/applications")
def queue() -> list[dict]:
    latest = db.latest_outcomes()
    return [{"id": i, "documents": len(db.documents(i)), "latest": latest.get(i)} for i in db.application_ids()]


@router.get("/api/applications/{application_id}")
def one(application_id: str) -> dict:
    docs = db.documents(application_id)
    if not docs:
        raise HTTPException(404, f"No application {application_id}")
    with db.connect() as conn:
        actions = conn.execute("select id, kind, target, payload, payload_sha, status, approved_by, external_id "
                               "from actions where application_id = %s and run_id not in (select run_id from eval_runs) "
                               "order by created_at desc", (application_id,)).fetchall()
        audit = conn.execute("select at::text, actor, event, subject, detail from audit where (subject = %s "
                             "or subject in (select id from actions where application_id = %s)) and not exists ("
                             "select 1 from eval_runs e left join actions a on a.run_id = e.run_id "
                             "where e.run_id = detail->>'run_id' or a.id = subject) order by id desc limit 40",
                             (application_id, application_id)).fetchall()
    for a in actions:
        a["payload"] = json.loads(a["payload"])
    return {"id": application_id, "documents": [{"name": d.name, "text": d.text} for d in docs],
            "runs": db.latest_runs(application_id), "actions": actions, "audit": audit}


@router.get("/api/approvers")
def approvers() -> list[dict]:
    return json.loads((db.ROOT / "data" / "approvers.json").read_text())["people"]


@router.get("/api/signin")
def signin() -> dict:
    """Where the sign-in page is, once your gate asks for signatures (Friday)."""
    import importlib.util
    return {"url": f"http://localhost:{os.environ.get('SIGNIN_PORT', '8098')}/sign" if importlib.util.find_spec("app.identity") else None}


def _gate():
    try:
        return importlib.import_module("app.gate")
    except ModuleNotFoundError as err:
        if err.name in ("app.gate",):
            raise HTTPException(501, "Write app/gate.py first: the buttons call it.") from err
        raise


@router.post("/api/actions/{action_id}/{decision}", dependencies=[Depends(same_desk_only)])
async def decide(action_id: str, decision: str, request: Request) -> dict:
    body = await request.json()
    if not isinstance(body, dict) or not isinstance(body.get("approver"), str):
        raise HTTPException(422, "Send {\"approver\": ..., \"seen_sha\": ..., \"note\": ...}")
    gate = _gate()
    if decision == "approve":
        result = gate.approve(action_id, body["approver"], str(body.get("seen_sha") or ""))
    elif decision == "send_back":
        result = gate.send_back(action_id, body["approver"], str(body.get("note") or ""))
    elif decision == "reject":
        result = gate.reject(action_id, body["approver"], str(body.get("note") or ""))
    elif decision in ("withdraw", "arrived", "reopen") and hasattr(gate, decision):
        result = getattr(gate, decision)(action_id, body["approver"])
    else:
        raise HTTPException(404, "approve, send_back, reject, withdraw, arrived or reopen")
    if not result.get("ok"):
        raise HTTPException(409, result)
    return result
