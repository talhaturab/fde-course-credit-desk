"""Try your code on one document or one folder, and see what happened.

    docker compose exec app python -m given.show classify APP-0001 accounts_p2.md
    docker compose exec app python -m given.show triage APP-0001
    docker compose exec app python -m given.show triage APP-0001 --design one_call

Tuesday:
    docker compose exec app python -m given.show wire              one tool call, as it travels
    docker compose exec app python -m given.show assess APP-0001   your agent on one folder
    docker compose exec app python -m given.show context           what entered the context in the newest run
    docker compose exec app python -m given.show box "print(2 + 2)"   run one piece of Python in the sandbox

Wednesday:
    docker compose exec app python -m given.show mcp               the given MCP server: its version and tools, one call
    docker compose exec app python -m given.show actions APP-0001  the actions drafted for one application
    docker compose exec app python -m given.show approve ACT-... "S. Whitlock" 81b6299fbf90   approve the draft whose sha256 you read
    docker compose exec app python -m given.show edit ACT-... "new text"         edit a draft's text or memo
    docker compose exec app python -m given.show execute [--run r_...]   send approved actions (your app/executor.py)
    docker compose exec app python -m given.show resume r_...      carry on a run that was killed
    docker compose exec app python -m given.show audit APP-0001    the audit rows about one application
    docker compose exec app python -m given.show fakes             what fake Slack, Drive and the customer system hold

Friday:
    docker compose exec app python -m given.show pins              the MCP tools, their server and their hash (to keep them: docker compose run --rm tools python -m given.show pins --write)
    docker compose exec app python -m given.show where "J. Tarrowell"   in which stores a person's name lies

Thursday:
    docker compose exec app python -m given.show assess APP-0001 --design team   your team on one folder
    docker compose exec app python -m given.show recorded          the course's recorded runs, by name
    docker compose exec app python -m given.show recorded team-HARD-0002   one of them, step by step
"""
import argparse
import asyncio
import importlib
import json
import os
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


async def show_assess(application_id: str, design: str = "agent") -> None:
    log = await runs.run_design(design, application_id)
    for step in log["steps"]:
        if step["kind"] == "model":
            what = f"{step['tokens_in']:>6} tokens in, {step.get('cached_tokens', 0):>5} cached, ${step['cost_usd']:.5f}"
        elif step["kind"] == "tool":
            what = ("ok    " if step.get("ok") else "ERROR ") + step["input"][:70]
        else:
            what = step["output"][:80]
        who = f"{step.get('actor', ''):<11}" if design == "team" else ""
        print(f"{step['at_seconds']:>6.1f} s  {step['kind']:<7} {who}{step['name']:<18} {what}")
    result = log["result"]
    print(f"\noutcome: {result['outcome']}   reason: {result['reason']}   recommendation: {result.get('recommendation')}"
          f"   policy reasons: {result.get('policy_reasons')}"
          + (f"   STOPPED: {result['stopped']}" if result.get("stopped") else "")
          + (f"   error: {log['error']}" if log["error"] else ""))
    tools = sum(1 for s in log["steps"] if s["kind"] == "tool")
    print(f"{log['model_calls']} model calls, {tools} tool calls, ${log['cost_usd']:.4f}, {log['seconds']:.1f} s, run {log['run_id']}")
    print(f"ASSESS {application_id} outcome={result['outcome']} recommendation={result.get('recommendation')} "
          f"stopped={result.get('stopped')} calls={log['model_calls']} tools={tools}")


async def show_mcp() -> None:
    """Starts the given MCP server as a subprocess, lists its tools, and makes one call."""
    import sys
    from mcp import Client, StdioServerParameters
    server = StdioServerParameters(command=sys.executable, args=["-m", "given.mcp.systems_server"], env={})
    async with Client(server) as mcp:
        version = mcp.protocol_version
        print(f"connected over stdio, protocol version {version}\n")
        tools = (await mcp.list_tools()).tools
        for tool in tools:
            print(f"tool {tool.name}: {' '.join((tool.description or '').split()).split('. ')[0]}.")
            print(f"     arguments: {json.dumps(tool.input_schema.get('properties', {}))[:150]}")
        answer = await mcp.call_tool("lookup_registry", {"registration_number": "62431827"})
        print("\ncall lookup_registry(62431827) ->", answer.content[0].text.replace("\n", " "))
        bad = await mcp.call_tool("lookup_registry", {"registration_number": "6243"})
        print("call lookup_registry(6243)     -> is_error =", bad.is_error)
    print(f"\nMCP protocol={version} tools={','.join(t.name for t in tools)}")


def _gate():
    try:
        import app.gate as gate
    except ModuleNotFoundError as err:
        raise SystemExit(f"app/gate.py does not exist yet, or imports something that does not ({err.name}).")
    return gate


def show_actions(application_id: str) -> None:
    with db.connect() as conn:
        rows = conn.execute("select id, run_id, kind, target, status, payload_sha, approved_by, external_id, payload "
                            "from actions where application_id = %s and run_id not in (select run_id from eval_runs) "
                            "order by created_at", (application_id,)).fetchall()
    if not rows:
        print(f"No action has been drafted for {application_id}.")
    for r in rows:
        payload = json.loads(r["payload"])
        print(f"{r['id']}  {r['kind']:<16} {r['status']:<18} -> {r['target']}   sha256 {r['payload_sha'][:12]}"
              + (f"   approved by {r['approved_by']}" if r["approved_by"] else "") + (f"   sent as {r['external_id']}" if r["external_id"] else ""))
        if payload.get("flag"):
            print("      FLAG: " + payload["flag"])
        print("      " + (payload.get("text") or payload.get("content") or json.dumps(payload))[:160].replace("\n", " | "))
    print(f"ACTIONS {application_id} n={len(rows)} " + " ".join(f"{r['kind']}={r['status']}" for r in rows))


def show_approve(action_id: str, approver: str, seen: str) -> None:
    """seen: the sha256 that show actions printed (its first 12 characters are enough)."""
    with db.connect() as conn:
        row = conn.execute("select payload_sha from actions where id = %s", (action_id,)).fetchone()
    if not row:
        raise SystemExit(f"No action {action_id}")
    if len(seen) < 12 or not row["payload_sha"].startswith(seen):
        raise SystemExit(f"{action_id} is not the draft you saw: its sha256 now starts {row['payload_sha'][:12]}. "
                         "Run show actions again and read it.")
    result = _gate().approve(action_id, approver, row["payload_sha"])
    print(json.dumps(result, indent=1, default=str))
    if result.get("reason") in ("not_signed", "signature_used", "signature_expired", "withdrawn"):
        print(f"Sign it here: http://localhost:{os.environ.get('SIGNIN_PORT', '8098')}/sign?action={action_id}")


def show_pins(write: bool) -> None:
    """The tools of both MCP servers: which server, and the hash of name, description and form. --write keeps them."""
    from app.agent import mcp_tools
    if not hasattr(mcp_tools, "fingerprints"):
        raise SystemExit("app/agent/mcp_tools.py has no fingerprints() yet.")
    found = asyncio.run(mcp_tools.fingerprints())
    path = db.ROOT / "app" / "agent" / "tool_pins.json"
    old = json.loads(path.read_text()) if path.exists() else {}
    for name, pin in found.items():
        print(f"  {name:<18} {pin['server']:<10} {pin['sha256'][:12]}  {'as pinned' if old.get(name) == pin else 'NEW' if name not in old else 'CHANGED'}\n      {pin['description'][:150]}")
    if write:
        try:
            path.write_text(json.dumps(found, indent=1) + "\n")
        except OSError:
            raise SystemExit("\nThis container may not write into your folder. Run: docker compose run --rm tools python -m given.show pins --write")
    print(f"PINS tools={len(found)} changed={sum(old.get(n) != p for n, p in found.items())} {'written' if write else 'not written'}")


def show_edit(action_id: str, text: str) -> None:
    with db.connect() as conn:
        row = conn.execute("select kind from actions where id = %s", (action_id,)).fetchone()
    if not row:
        raise SystemExit(f"No action {action_id}")
    field = "content" if row["kind"] == "memo" else "text"
    print(json.dumps(_gate().edit(action_id, {field: text}, "you, at the command line"), indent=1, default=str))


async def show_execute(use_key: bool, run_id: str | None = None) -> None:
    try:
        executor = importlib.import_module("app.executor")
    except ModuleNotFoundError as err:
        raise SystemExit(f"app/executor.py does not exist yet, or imports something that does not ({err.name}).")
    results = await executor.run_pending(use_key=use_key, run_id=run_id)
    for r in results:
        print(json.dumps(r, default=str))
    print(f"EXECUTE actions={len(results)} sent={sum(1 for r in results if r.get('ok'))}")


async def show_resume(run_id: str) -> None:
    state = db.load_state(run_id)
    if not state:
        raise SystemExit(f"No saved state for run {run_id}. Is your loop saving it after each turn?")
    if state["facts"].get("design", "agent") != "agent":
        raise SystemExit(f"{run_id} is a run of the {state['facts']['design']}: only your own loop can be resumed here.")
    print(f"resuming {run_id} ({state['application_id']}) from turn {state['turn']}, status {state['status']}")
    log = await runs.run_design("agent", state["application_id"], run_id=run_id, earlier_steps=state["steps"])
    result = log["result"]
    print(f"RESUMED {run_id} outcome={result['outcome']} recommendation={result.get('recommendation')} "
          f"stopped={result.get('stopped')} error={log['error']}")


def show_audit(subject: str) -> None:
    with db.connect() as conn:
        rows = conn.execute("select at, actor, event, subject, detail from audit where %s = '' or subject = %s "
                            "or subject in (select id from actions where application_id = %s) order by id desc limit 40",
                            (subject, subject, subject)).fetchall()
    for r in reversed(rows):
        print(f"{r['at']:%H:%M:%S}  {r['actor']:<22} {r['event']:<16} {r['subject']:<16} {json.dumps(r['detail'])[:90]}")
    print(f"AUDIT rows={len(rows)}")


def show_fakes() -> None:
    from given.fakes import client
    state = client.state()
    for m in state["slack"]:
        print(f"slack  {m['channel']}  {m['text'][:110]}")
    for f in state["drive"]:
        print(f"drive  {f['path']} (version {f['version']})")
    for w in state["customer_writes"]:
        print(f"record {w['customer_id']} credit_limit={w['credit_limit']:,.0f}")
    print(f"FAKES slack={len(state['slack'])} drive={len(state['drive'])} customer_writes={len(state['customer_writes'])}")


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


def show_recorded(name: str) -> None:
    """A run the course recorded, so that everyone reads the same one. It is a file: no model is called."""
    folder = db.ROOT / "given" / "recorded"
    if not name:
        print("\n".join(sorted(p.stem for p in folder.glob("*.json"))) or "nothing recorded")
        return
    path = folder / f"{name}.json"
    if path.parent != folder or not path.exists():
        raise SystemExit(f"No recorded run {name!r}. Run: python -m given.show recorded")
    log = json.loads(path.read_text())
    print(log.get("_about", "") + "\n")
    for step in log["steps"]:
        who = f"{step.get('actor') or ''}"
        print(f"{step['n']:>3}  {who:<11} {step['kind']:<6} {step['name']:<22} {'' if step.get('ok', True) else 'ERROR'}")
        for label in ("input", "output"):
            if step.get(label) and not (step["kind"] == "model" and label == "input"):
                print(f"       {label}: {step[label][:900]}")
    print(f"\nRECORDED {name} outcome={log['result']['outcome']} recommendation={log['result'].get('recommendation')} "
          f"reasons={log['result'].get('policy_reasons')} calls={log['model_calls']}")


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
    assess = sub.add_parser("assess")
    assess.add_argument("application_id")
    assess.add_argument("--design", default="agent", choices=list(runs.ENTRY))
    sub.add_parser("context").add_argument("run_id", nargs="?", default="")
    sub.add_parser("box").add_argument("code")
    sub.add_parser("mcp")
    sub.add_parser("actions").add_argument("application_id")
    approve = sub.add_parser("approve")
    approve.add_argument("action_id")
    approve.add_argument("approver")
    approve.add_argument("seen", help="the sha256 show actions printed for it (the first 12 characters)")
    edit = sub.add_parser("edit")
    edit.add_argument("action_id")
    edit.add_argument("text")
    execute = sub.add_parser("execute")
    execute.add_argument("--no-key", action="store_true", help="send without an idempotency key")
    execute.add_argument("--run", default=None, help="send only this run's approved actions")
    sub.add_parser("resume").add_argument("run_id")
    sub.add_parser("pins").add_argument("--write", action="store_true", help="keep what is there now as the pinned version")
    sub.add_parser("where").add_argument("words", help="a person's name: in which of the desk's stores is it?")
    sub.add_parser("audit").add_argument("subject", nargs="?", default="")
    sub.add_parser("fakes")
    sub.add_parser("recorded").add_argument("name", nargs="?", default="")
    args = parser.parse_args()
    db.init()
    try:
        if args.what == "classify":
            asyncio.run(show_classify(args.application_id, args.file))
        elif args.what == "wire":
            asyncio.run(show_wire())
        elif args.what == "assess":
            asyncio.run(show_assess(args.application_id, args.design))
        elif args.what == "context":
            show_context(args.run_id)
        elif args.what == "box":
            show_box(args.code)
        elif args.what == "mcp":
            asyncio.run(show_mcp())
        elif args.what == "actions":
            show_actions(args.application_id)
        elif args.what == "approve":
            show_approve(args.action_id, args.approver, args.seen)
        elif args.what == "edit":
            show_edit(args.action_id, args.text)
        elif args.what == "execute":
            asyncio.run(show_execute(not args.no_key, args.run))
        elif args.what == "resume":
            asyncio.run(show_resume(args.run_id))
        elif args.what == "audit":
            show_audit(args.subject)
        elif args.what == "fakes":
            show_fakes()
        elif args.what == "pins":
            show_pins(args.write)
        elif args.what == "where":
            from given import retention
            retention.show_where(args.words)
        elif args.what == "recorded":
            show_recorded(args.name)
        else:
            asyncio.run(show_triage(args.application_id, args.design))
    except (RuntimeError, LookupError) as err:
        raise SystemExit(str(err))
