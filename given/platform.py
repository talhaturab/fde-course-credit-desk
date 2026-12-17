"""The three routes a cloud agent runtime calls. Given: do not edit.

GET  /ping          AgentCore Runtime's health check. 200 and {"status": "Healthy"}.
GET  /readiness     Foundry Agent Service's health check. 200 when the service can take work.
POST /invocations   Both runtimes send the caller's JSON here. JSON in, JSON out.

/invocations reads "action" from the JSON and runs the function registered for it:

    @platform.action("triage")
    async def triage_action(payload: dict) -> dict: ...
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Awaitable, Callable

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response

from given import db

router = APIRouter()
ACTIONS: dict[str, Callable[[dict], Awaitable[dict]]] = {}
SESSION_HEADERS = ("x-agent-session-id", "x-amzn-bedrock-agentcore-runtime-session-id")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()  # runs once, before the first request: tables made, applications loaded
    yield


def action(name: str):
    """Registers a function as an action of POST /invocations."""
    def register(fn):
        if name in ACTIONS and ACTIONS[name].__module__ == fn.__module__ and ACTIONS[name].__qualname__ != fn.__qualname__:
            raise ValueError(f"There are two actions named {name!r}. The second would quietly replace the first.")
        ACTIONS[name] = fn
        return fn
    return register


@action("echo")
async def echo(payload: dict) -> dict:
    return {"you_sent": payload}


@router.get("/ping")
def ping() -> dict:
    return {"status": "Healthy"}


@router.get("/readiness")
def readiness(response: Response) -> dict:
    ok = db.ready()
    if not ok:
        response.status_code = 503
    return {"ready": ok, "database": "ok" if ok else "not reachable, or no applications loaded"}


@router.post("/invocations")
async def invocations(request: Request) -> dict:
    # A web page on another site may send text/plain without asking first; JSON it may not.
    if not (request.headers.get("content-type") or "").startswith("application/json"):
        raise HTTPException(415, "Send JSON (Content-Type: application/json).")
    if request.headers.get("origin") is not None:
        raise HTTPException(403, "A request from a web page is refused.")
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400, "The body must be JSON.")
    name = payload.get("action") if isinstance(payload, dict) else None
    if name not in ACTIONS:
        raise HTTPException(400, f"Unknown action {name!r}. Known actions: {', '.join(sorted(ACTIONS))}")
    result = await ACTIONS[name](payload)
    session = next((request.headers[h] for h in SESSION_HEADERS if h in request.headers), None)
    return {"action": name, "session": session, "caller": request.headers.get("x-agent-user-id"), "result": result}
