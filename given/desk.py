"""The reviewer's desk: a read-only screen over the database. Given: do not edit."""
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse

from given import db

router = APIRouter(prefix="/desk", include_in_schema=False)
PAGE = Path(__file__).with_name("desk.html")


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
    return {"id": application_id, "documents": [{"name": d.name, "text": d.text} for d in docs],
            "runs": db.latest_runs(application_id)}
