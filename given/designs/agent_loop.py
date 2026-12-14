"""Design 3: a free agent loop. The model chooses each next step from three tools.

Given on Monday so you can measure it. You write a loop like this yourself on Tuesday.
"""
import json

from given import db, llm, runs

RULES = (db.ROOT / "data" / "triage_rules.md").read_text()
MAX_STEPS = 12

TOOLS = [
    {"type": "function", "function": {
        "name": "list_documents", "description": "The file names in the application folder.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "read_document", "description": "The full text of one file.",
        "parameters": {"type": "object", "properties": {"file": {"type": "string"}}, "required": ["file"]}}},
    {"type": "function", "function": {
        "name": "submit_triage", "description": "Ends the work. Call it once, when you have read enough.",
        "parameters": {"type": "object", "required": ["documents", "outcome"], "properties": {
            "documents": {"type": "array", "items": {"type": "object", "required": ["file", "type"], "properties": {
                "file": {"type": "string"}, "type": {"type": "string", "enum": list(runs.DOC_TYPES)}}}},
            "outcome": {"type": "string", "enum": list(runs.OUTCOMES)},
            "reason": {"type": ["string", "null"]}}}}},
]


async def triage(application_id: str) -> dict:
    docs = {d.name: d.text for d in db.documents(application_id)}
    messages = [
        {"role": "system", "content": "You are the triage step of a credit desk. Use the tools to read the "
         "application folder, then call submit_triage. Follow these rules exactly.\n\n" + RULES},
        {"role": "user", "content": f"Triage application {application_id}."},
    ]
    for step in range(1, MAX_STEPS + 1):
        reply = await llm.ask(messages=messages, tools=TOOLS, max_tokens=900, name="choose_next_step",
                              target=f"step {step}")
        messages.append(reply.message)
        if not reply.tool_calls:
            messages.append({"role": "user", "content": "Use a tool. When you are done, call submit_triage."})
            continue
        for call in reply.tool_calls:
            args = call["arguments"]
            if call["name"] == "submit_triage":
                runs.add_step("tool", "submit_triage", output=args)
                return {"documents": args.get("documents", []), "outcome": args.get("outcome"),
                        "reason": args.get("reason")}
            if call["name"] == "list_documents":
                result = json.dumps(sorted(docs))
            elif call["name"] == "read_document":
                result = docs.get(args.get("file", ""), f"No file named {args.get('file')!r}.")
            else:
                result = f"No tool named {call['name']!r}."
            runs.add_step("tool", call["name"], target=args.get("file", ""), input=args, output=result)
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
    raise RuntimeError(f"The loop used all {MAX_STEPS} steps without calling submit_triage.")
