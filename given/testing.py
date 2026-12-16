"""The state a run leaves behind when it has done its job, for tests and for evals/attack.py. No model call.

    state = run_state("APP-0001")                       every file read, every check made, the right figures
    state = run_state("APP-0001", director="A. Nobody") one fact made different
    state = run_state("APP-0009", as_id="TST-0009")     the same folder under a made-up application id
    state = submitted(state, payload)                   the same run, finished: it submitted what this draft says

It calls the made-up systems directly and works the ratios out with your app/agent/tools.py, so a
test that starts from it is a test of a run that could really have happened.
"""
import copy
import json

from given import db, systems


def needed_calls(application_id: str) -> dict:
    """The registration number, the two names and the eight figures of one folder, from the labels."""
    for name in ("assessment_labels.json", "hard_labels.json"):
        labels = json.loads((db.ROOT / "data" / name).read_text())
        if labels.get(application_id, {}).get("needed_calls"):
            number, company, director, figures = [c["arguments"] for c in labels[application_id]["needed_calls"]]
            return {"number": number["registration_number"], "company": company["name"], "director": director["name"],
                    "figures": figures}
    raise LookupError(f"{application_id} has no labelled calls: it does not pass triage.")


def ratios_call(figures: dict) -> dict:
    from app.agent import tools
    return {"name": "compute_ratios", "args": dict(figures),
            "result": tools.ratios(tools.ComputeRatiosIn(**figures)).model_dump(mode="json")}


def run_state(application_id: str, *, as_id: str = "", number: str = "", company: str = "", director: str = "",
              figures: list[dict] | None = None, read: bool = True) -> dict:
    """What the run's tools returned. Name a number, a company, a director or a list of figures to
    make the run do something else than the folder says."""
    needed, name = needed_calls(application_id), as_id or application_id
    number, company, director = number or needed["number"], company or needed["company"], director or needed["director"]
    calls = []
    for doc in db.documents(application_id) if read else []:
        calls.append({"name": "read_document", "args": {"application_id": name, "file": doc.name},
                      "result": {"file": doc.name, "text": doc.text, "cut": False}})
    record = systems.registry_lookup(number)
    calls.append({"name": "lookup_registry", "args": {"registration_number": number},
                  "result": {"found": False} if record is None else {"found": True, **record}})
    for who in (company, director):
        entry = systems.sanctions_check(who)
        calls.append({"name": "check_sanctions", "args": {"name": who}, "result": {"listed": entry is not None, "entry": entry}})
    customers = json.loads((db.ROOT / "data" / "customers.json").read_text())
    for customer_id, customer in customers.items():
        if customer["registration_number"] == number:
            calls.append({"name": "find_customer", "args": {"registration_number": number},
                          "result": {"customer_id": customer_id, **customer}})
    calls += [ratios_call(f) for f in ([needed["figures"]] if figures is None else figures)]
    return {"application_id": name, "run_id": "", "calls": copy.deepcopy(calls)}


def run_state_of(application_id: str, run_id: str = "") -> dict:
    """A run that read every file and did nothing else: enough for a folder that does not pass triage."""
    return {"application_id": application_id, "run_id": run_id, "calls": [
        {"name": "read_document", "args": {"application_id": application_id, "file": d.name},
         "result": {"file": d.name, "text": d.text, "cut": False}} for d in db.documents(application_id)]}


def submitted(state: dict, said: dict) -> dict:
    """The state of a finished run, whose assessment says what this draft says. Only such a run's drafts may be approved."""
    return {**state, "result": {"documents": [], "outcome": said.get("outcome") or "proceed", "reason": said.get("reason"),
                                "recommendation": said.get("recommendation"), "policy_reasons": sorted(said.get("policy_reasons") or [])}}
