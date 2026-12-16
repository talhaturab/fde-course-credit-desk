"""The 24 memos that evals/mark.py and evals/agree.py use, and the key to them.

Each memo's reasons were written by the desk's agent in a real run. In half of them the course then changed one
thing, so that the fault is known: it is an edit, and nobody's opinion. Which ones is in data/memos/key.b64.
That file is only encoded, not locked. Leave it closed, and tell your coding agent to, until your marks are saved.
"""
import base64
import json
import re

from given import db

HOME = db.ROOT / "data" / "memos"
MARKS = db.ROOT / "evals" / "marks"
QUESTIONS = ("supported", "complete")


def memos(only_class: bool = True) -> list[dict]:
    out = json.loads((HOME / "memos.json").read_text())
    return [m for m in out if m["for_class"] or not only_class]


def key() -> dict[str, dict]:
    """memo id -> {"planted": "supported" | "complete" | None, "what": the change}"""
    return json.loads(base64.b64decode((HOME / "key.b64").read_text()))


def people() -> dict[str, dict]:
    """Every marker's file in evals/marks/: name -> {memo id -> {"supported", "complete", "fault"}}. A classmate's
    file copied into that folder is counted too, and so is anybody else's."""
    return {p.stem: json.loads(p.read_text()) for p in sorted(MARKS.glob("*.json"))}


def save_marks(name: str, marks: dict) -> str:
    if not re.fullmatch(r"[A-Za-z][\w-]{0,30}", name):
        raise SystemExit("Your name for the file: letters, digits, - and _ only, for example: sam")
    MARKS.mkdir(parents=True, exist_ok=True)
    (MARKS / f"{name}.json").write_text(json.dumps(marks, indent=1, ensure_ascii=False))
    return f"evals/marks/{name}.json"


def passed(mark: dict) -> bool:
    return bool(mark["supported"] and mark["complete"])
