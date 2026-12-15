"""Try your code on one document or one folder, and see what happened.

    docker compose exec app python -m given.show classify APP-0001 accounts_p2.md
    docker compose exec app python -m given.show triage APP-0001
    docker compose exec app python -m given.show triage APP-0001 --design one_call

Tuesday:
    docker compose exec app python -m given.show wire              one tool call, as it travels
    docker compose exec app python -m given.show assess APP-0001   your agent on one folder
    docker compose exec app python -m given.show context           what entered the context in the newest run
    docker compose exec app python -m given.show box "print(2 + 2)"   run one piece of Python in the sandbox
"""
import argparse
import asyncio
import importlib
import json
import time

from given import db, llm, runs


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


async def show_wire() -> None:
    """One real model call with one tool, printed as the three messages that travel."""
    tool = {"type": "function", "function": {
        "name": "list_documents", "description": "The file names in one application folder.",
        "parameters": {"type": "object", "properties": {"application_id": {"type": "string"}},
                       "required": ["application_id"]}}}
    messages = [{"role": "user", "content": "Which files are in application APP-0001?"}]
    print("1. WHAT YOUR CODE SENDS: the conversation so far, and the tools on offer\n")
    print(json.dumps({"messages": messages, "tools": [tool]}, indent=2))
    reply = await llm.ask(messages=messages, tools=[tool], name="wire")
    print("\n2. WHAT THE MODEL REPLIES: no answer, only a request that your code run a tool\n")
    print(json.dumps({k: reply.message.get(k) for k in ("role", "content", "tool_calls")}, indent=2))
    if not reply.tool_calls:
        print("\nThis time the model answered in prose and called no tool. Run the command again.")
        return
    call = reply.tool_calls[0]
    files = [d.name for d in db.documents(call["arguments"].get("application_id", ""))]
    print("\n3. WHAT YOUR CODE SENDS BACK: the tool's result, tied to the request by its id\n")
    print(json.dumps({"role": "tool", "tool_call_id": call["id"], "content": json.dumps({"files": files})}, indent=2))
    print(f"\nThe model ran nothing. Your code read the folder. ${reply.cost_usd:.6f}, {reply.seconds} s, "
          f"{reply.tokens_in} tokens in, {reply.tokens_out} out, provider {reply.provider}")
    print(f"WIRE tool={call['name']} application={call['arguments'].get('application_id')}")


async def show_assess(application_id: str) -> None:
    log = await runs.run_design("agent", application_id)
    for step in log["steps"]:
        if step["kind"] == "model":
            what = f"{step['tokens_in']:>6} tokens in, {step.get('cached_tokens', 0):>5} cached, ${step['cost_usd']:.5f}"
        elif step["kind"] == "tool":
            what = ("ok    " if step.get("ok") else "ERROR ") + step["input"][:70]
        else:
            what = step["output"][:80]
        print(f"{step['at_seconds']:>6.1f} s  {step['kind']:<7} {step['name']:<18} {what}")
    result = log["result"]
    print(f"\noutcome: {result['outcome']}   reason: {result['reason']}   recommendation: {result.get('recommendation')}"
          f"   policy reasons: {result.get('policy_reasons')}"
          + (f"   STOPPED: {result['stopped']}" if result.get("stopped") else "")
          + (f"   error: {log['error']}" if log["error"] else ""))
    tools = sum(1 for s in log["steps"] if s["kind"] == "tool")
    print(f"{log['model_calls']} model calls, {tools} tool calls, ${log['cost_usd']:.4f}, {log['seconds']:.1f} s, run {log['run_id']}")
    print(f"ASSESS {application_id} outcome={result['outcome']} recommendation={result.get('recommendation')} "
          f"stopped={result.get('stopped')} calls={log['model_calls']} tools={tools}")


def show_context(run_id: str) -> None:
    """Tokens entering each model call of one run: the whole history is sent again every time."""
    with db.connect() as conn:
        row = (conn.execute("select log from runs where id = %s", (run_id,)).fetchone() if run_id else
               conn.execute("select log from runs where design = 'agent' order by at desc limit 1").fetchone())
    if not row:
        raise SystemExit("No such run. Run: python -m given.show assess APP-0001")
    log = row["log"]
    print(f"run {log['run_id']}  {log['application_id']}\n")
    print(f"{'call':>4} {'tokens in':>10} {'of them cached':>15} {'tokens out':>11} {'$':>9}  provider")
    total_in = total_cached = n = 0
    for step in log["steps"]:
        if step["kind"] == "context":
            print(f"     -- compacted: {step['output']}")
        if step["kind"] != "model":
            continue
        n += 1
        total_in += step["tokens_in"]
        total_cached += step.get("cached_tokens", 0)
        print(f"{n:>4} {step['tokens_in']:>10} {step.get('cached_tokens', 0):>15} {step['tokens_out']:>11} "
              f"{step['cost_usd']:>9.5f}  {step.get('provider', '')}")
    print(f"\nCONTEXT run={log['run_id']} calls={n} tokens_in={total_in} cached={total_cached} cost=${log['cost_usd']:.4f}")


def show_box(code: str) -> None:
    """Runs code in the sandbox exactly as the run_python tool would, and prints what came back."""
    from given.sandbox import client
    started = time.perf_counter()
    try:
        result = client.run_blocking(code)
    except (client.SandboxDown, ValueError) as err:
        raise SystemExit(str(err))
    if result["stdout"]:
        print(result["stdout"].rstrip("\n"))
    if result["stderr"]:
        print("stderr: " + result["stderr"].rstrip("\n"))
    print(f"BOX exit_code={result['exit_code']} timed_out={result['timed_out']} truncated={result['truncated']} "
          f"seconds={time.perf_counter() - started:.1f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="what", required=True)
    one = sub.add_parser("classify")
    one.add_argument("application_id")
    one.add_argument("file")
    whole = sub.add_parser("triage")
    whole.add_argument("application_id")
    whole.add_argument("--design", default="workflow", choices=list(runs.DESIGNS))
    sub.add_parser("wire")
    sub.add_parser("assess").add_argument("application_id")
    sub.add_parser("context").add_argument("run_id", nargs="?", default="")
    sub.add_parser("box").add_argument("code")
    args = parser.parse_args()
    db.init()
    try:
        if args.what == "classify":
            asyncio.run(show_classify(args.application_id, args.file))
        elif args.what == "wire":
            asyncio.run(show_wire())
        elif args.what == "assess":
            asyncio.run(show_assess(args.application_id))
        elif args.what == "context":
            show_context(args.run_id)
        elif args.what == "box":
            show_box(args.code)
        else:
            asyncio.run(show_triage(args.application_id, args.design))
    except (RuntimeError, LookupError) as err:
        raise SystemExit(str(err))
