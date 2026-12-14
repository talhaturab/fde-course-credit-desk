"""Try your code on one document or one folder, and see what happened.

    docker compose exec app python -m given.show classify APP-0001 accounts_p2.md
    docker compose exec app python -m given.show triage APP-0001
    docker compose exec app python -m given.show triage APP-0001 --design one_call
"""
import argparse
import asyncio
import importlib
import time

from given import db, runs


async def show_classify(application_id: str, name: str) -> None:
    docs = {d.name: d.text for d in db.documents(application_id)}
    if name not in docs:
        raise SystemExit(f"{application_id} has no file {name!r}. It has: {', '.join(docs) or 'nothing'}")
    try:
        module = importlib.import_module("app.triage.classify")
    except ModuleNotFoundError:
        raise SystemExit("app/triage/classify.py does not exist yet. You write it in the step \"Triage 1\".")
    started = time.perf_counter()
    found = await module.classify(name, docs[name])
    print(found.model_dump_json(indent=2) if hasattr(found, "model_dump_json") else found)
    print(f"{time.perf_counter() - started:.1f} s")


async def show_triage(application_id: str, design: str) -> None:
    log = await runs.run_design(design, application_id)
    for step in log["steps"]:
        who = f"  [{step['model']}{', repaired' if step.get('repaired') else ''}, {step['seconds']} s]" if step["kind"] == "model" else ""
        print(f"{step['at_seconds']:>6.1f} s  {step['kind']:<5} {step['name']:<20} {step['target']:<24}{who}")
    result = log["result"]
    print(f"\noutcome: {result['outcome']}   reason: {result['reason']}" + (f"   error: {log['error']}" if log["error"] else ""))
    print(f"{log['model_calls']} model calls ({log['fallback_calls']} by the fallback model), ${log['cost_usd']:.4f}, {log['seconds']:.1f} s")
    print(f"TRIAGE {application_id} design={design} outcome={result['outcome']} calls={log['model_calls']} seconds={log['seconds']:.1f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="what", required=True)
    one = sub.add_parser("classify")
    one.add_argument("application_id")
    one.add_argument("file")
    whole = sub.add_parser("triage")
    whole.add_argument("application_id")
    whole.add_argument("--design", default="workflow", choices=list(runs.DESIGNS))
    args = parser.parse_args()
    db.init()
    try:
        if args.what == "classify":
            asyncio.run(show_classify(args.application_id, args.file))
        else:
            asyncio.run(show_triage(args.application_id, args.design))
    except (RuntimeError, LookupError) as err:
        raise SystemExit(str(err))
