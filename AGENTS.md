# Rules for the coding agent in this repository

You are helping a student build a credit desk, one small file at a time: on Monday its
triage, on Tuesday an agent loop of their own with its tools, on Wednesday the path from a
draft to an action a person approved, sent once.
The student must be able to explain every line you write. Work so that they can.

## How to work

1. **Plan before code.** When asked for a change, reply first with a short plan:
   the files you will touch, the functions with their arguments and return values,
   and the tests. Then stop and wait. Write code only after the student says go.
2. **One file at a time.** Do not create a file the plan did not name.
3. **A test with every function.** Tests go in `tests/`. A test never calls a real
   model: pass a fake in place of `llm.ask`.
4. **Small and plain.** No new dependency, no class where a function will do, no
   abstraction for a second use that does not exist yet. Type hints on every function.
5. **Never edit `given/`, `data/`, `compose.yaml` or the scorers in `evals/`.** They are
   the fixed parts. You may add folders under `evals/cases/`.
6. **Do not copy `given/designs/agent_loop.py` or `given/monday/`.** The student writes the
   loop in `app/agent/` to the specification they give you, which asks for more than
   that file does.
7. **Never read, print or write the contents of `.env`.**

## What is here

- `app/main.py` is the web service. `app/triage/` is where the student's code goes.
- `given/llm.py`: `await llm.ask(prompt, system=..., schema=PydanticModel, name=..., target=...)`
  is the only way to call a model. `reply.data` is the validated reply as a dict.
- `given/db.py`: `db.documents(application_id)` returns a list of `Document(name, text)`.
- `given/runs.py`: `runs.note(name, output)` records a step that is not a model call.
  `await runs.run_design("workflow", application_id)` runs `app/triage/workflow.py`
  and returns the saved run log.
- `given/platform.py`: `@platform.action("name")` registers an action of `POST /invocations`.
- `data/triage_rules.md` is the specification for triage. Follow it exactly.

Tuesday, the agent (`app/agent/` is the student's):

- `await llm.ask(messages=history, tools=schemas, name=..., target=...)` calls the model with tools.
  `reply.tool_calls` is a list of `{"id", "name", "arguments"}` with `arguments` already a dict;
  `reply.message` is the assistant message to append to the history; `reply.cost_usd`,
  `reply.tokens_in` and `reply.cached_tokens` are what the call cost and carried.
- A tool's result goes back as `{"role": "tool", "tool_call_id": call["id"], "content": <a JSON string>}`.
- `given/systems.py`: `systems.registry_lookup(number)` and `systems.sanctions_check(name)` return
  a dict or `None`. They are the made-up systems of record. A test replaces them with a fake.
- `given/sandbox/client.py`: `await client.run(code)` runs Python in the sandbox container and
  returns `{"stdout", "stderr", "exit_code", "timed_out", "truncated"}`; it raises `SandboxDown`.
- `runs.add_step("tool", name, input=arguments, output=result, ok=result["ok"], args=arguments)`
  is how a tool call is written to the run log. The scorer reads `ok` and `args`.
- `data/credit_policy.md` is the specification for the recommendation.
- The loop's entry point is `async def assess(application_id) -> dict` in `app/agent/loop.py`.

Wednesday (the files are the student's; the interfaces below are what the given code calls):

- `app/policy.py`: `check(actor: str, tool: str, args: dict, state: dict)` returns an object with
  `ok`, `reason`, `message`; `offered(actor, tool) -> bool`. Default deny: a tool with no rule is refused.
  The actor is set by the calling code (`"agent"`, `"approver"`, `"executor"`), never read from arguments.
- `Registry.call(name, arguments, state)` asks the policy first. `state` is the run's dict:
  `{"application_id", "run_id", "calls": [...]}`.
- `app/gate.py`: `approve(action_id, approver, seen_sha)`, `send_back(action_id, approver, note)`,
  `reject(action_id, approver, note)`, `edit(action_id, changes, editor)`; each returns
  `{"ok": True, ...}` or `{"ok": False, "reason", "message"}` and never raises for a refusal.
- `app/executor.py`: `async run_pending(me=None, *, use_key=True, run_id=None) -> list[dict]` (only that run's actions when run_id is given; the scorer and the kill test pass it).
- `app/memory.py`: `recall(registration_number, directors, *, application_id)`; space from `MEMORY_SPACE`.
- `given/crash.py`: call `crash.point("after_draft")` right after a draft row is written, and
  `crash.point("after_claim")`, `"after_send"`, `"after_mark"` in the executor. `evals/kill_test.py` needs them.
- `given/fakes/client.py`: `post_message`, `put_file` (each takes `key=`); the customer record is
  changed only through the student's MCP server's `set_credit_limit` tool, by the executor.
- `db.save_state(...)`, `db.load_state(run_id)`, `runs.steps()`: what the loop needs to save and resume.
- An MCP server is started with `StdioServerParameters(..., env={...})` naming only what it needs.
  Never pass `os.environ` to it.

## Commands

Everything runs inside the container.

- Tests: `docker compose exec app pytest -q`
- One document: `docker compose exec app python -m given.show classify APP-0001 accounts_p2.md`
- One folder: `docker compose exec app python -m given.show triage APP-0001`
- Score: `docker compose exec app python -m evals.score --design workflow`
- One application: add `--only APP-0004`
- The agent on one folder: `docker compose exec app python -m given.show assess APP-0001`
- Score the agent: `docker compose exec app python -m evals.score_agent`
- Score whole runs: `docker compose exec app python -m evals.score_run`
- Kill test: `docker compose exec app python -m evals.kill_test`
