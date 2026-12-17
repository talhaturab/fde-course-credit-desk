"""The made-up systems of record the credit desk checks an applicant against.

A real client has a company registry and a sanctions screening service behind an
API. Here each is a JSON file in data/, read by the two functions below. Your
tools call these functions; your unit tests replace them with fakes of your own.

    systems.registry_lookup("62431827")  -> {"name": ..., "status": "active", "incorporated_on": "2011-04-19"} or None
    systems.sanctions_check("K. Halloran") -> {"name": ..., "kind": "person", "listed_on": ...} or None
"""
import json
import re

from given import db


class SystemDown(RuntimeError):
    """The system of record did not answer."""


def _load(name: str):
    """The records in data/, and from Friday also those that came with the sealed folders, once they are open."""
    try:
        records = json.loads((db.ROOT / "data" / name).read_text())
        more = db.ROOT / "runs" / "sealed" / name
        return records | json.loads(more.read_text()) if more.exists() and isinstance(records, dict) else \
            records + json.loads(more.read_text()) if more.exists() else records
    except OSError as err:
        raise SystemDown(f"{name} could not be read: {err}") from err


def registry_lookup(registration_number: str) -> dict | None:
    """The registry's record for an 8-digit registration number, or None when it has none."""
    return _load("registry.json").get(registration_number.strip())


def _plain(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


def sanctions_check(name: str) -> dict | None:
    """The list's entry for a name, or None. The match is exact once case, spaces and
    punctuation are set aside: a similar name is not a match."""
    wanted = _plain(name)
    for entry in _load("sanctions.json"):
        if _plain(entry["name"]) == wanted:
            return entry
    return None
