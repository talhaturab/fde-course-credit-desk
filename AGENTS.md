# Rules for the coding agent in this repository

You are helping a student build a credit desk, one small file at a time: on Monday its
triage, on Tuesday an agent loop of their own with its tools, on Wednesday the path from a
draft to an action a person approved, sent once, on Thursday the proof that it can be trusted.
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
   `evals/cases/my_attacks.py` and `EVALUATION.md` are the student's too.
6. **Do not copy `given/designs/agent_loop.py` or `given/monday/`.** The student writes the
   loop in `app/agent/` to the specification they give you, which asks for more than
   that file does.
7. **Never read, print or write the contents of `.env`.**
8. **Leave `data/memos/key.b64` closed**, and say nothing about which memos were changed, until the student's
   marks are saved in `evals/marks/`. The student marks first; that is the exercise.
9. **Never weaken a rule to turn a test green.** When a new policy rule turns an old test red, show the student what
   the rule said, and mend the state the test starts from (`given/testing.py`), not the rule.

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

Thursday (the files are the student's; the interfaces below are what the given code calls):

- `app/evidence.py`: `problem(args, state)` returns `None` or `(reason, message)`. `app/policy.py` calls it after a
  tool's own rule, for `submit_assessment`, the three drafts and `approve`. `state["calls"]` holds every tool
  result of the run as `{"name", "args", "result"}`. `earlier_outside(state)` returns `""` or the flag's sentence.
- `given/testing.py`: `run_state("APP-0001")` is the state of a run that did its job, for a test to start from.
- The field names the given code reads: `rationale` on `draft_memo`; `flag` in a draft's payload.
- `app/replay.py`: `Tape(case)` with `async ask(**asked)` in place of `llm.ask`, and
  `differences(case, tape, drafts, error) -> list[str]`. `evals/regress.py` calls both.
- `app/judge.py`: `async judge(memo, *, model="") -> {"supported", "complete", "fault", "cost_usd", "answered_by"}`.
  The judge's model is `llm.JUDGE`: `llm.ask(..., model=...)`.
- `app/agent/team.py`: `async def assess(application_id, *, ask=llm.ask) -> dict`. Prompts: `given/team_prompts.py`.
  `Registry.for_actor(name)` gives a copy of the registry for one member; the policy names the actors `supervisor`,
  `reader`, `checker`. The run's state carries `"design": "team"`.

Friday (the files are the student's; the interfaces below are what the given code calls):

- Never read, print or ask for the contents of `.env`, a passphrase or a token. The student types those.
- Never open `data/friday/`, `runs/sealed/` or `evals/sealed.py`'s results before the student has scored.
- `app/identity.py`: `signed(action_id, sha256, approver, purpose="approve")` for the gate and
  `at_send(action_id, sha256, approver, *, kind, real)` for the executor. Both return an object with `by`, `issuer`, `first`, or raise
  `NotProven` with `.reason` and `.message`. Signatures are JSON Web Tokens in the table `signatures`
  (`action_id, purpose, token`). Their claims: `iss, aud="credit-desk-executor", sub` (the person), `action, kind, sha256, purpose, exp, jti`.
  The public key of `iss="credit-desk-signin"` is at `SIGNIN_URL/keys`; `POST SIGNIN_URL/redeem {token, action_id, sha256, use}`
  answers `{ok, reason}` or `{ok, by, first}`. `given/scripted.py` signs for evals and tests as `iss="evals"`: accept it only when
  the receiver is not real.
- `app/gate.py` keeps `approve(action_id, approver, seen_sha)` and gains `withdraw`, `arrived`, `reopen` `(action_id, approver)`.
- The `app` container may only read the student's folder. A command that writes files there runs in the service `tools`:
  `docker compose run --rm tools python -m ...`.
- `app/agent/mcp_tools.py`: `fingerprints(servers) -> {tool: {"server", "sha256", "description"}}`, an exception named `ToolChanged`,
  the pins in `app/agent/tool_pins.json`; `params(module)` starts a server as user 65534 with `setpriv`.
- `app/resilience.py`: `async ask(**kw)` with the arguments and the reply of `llm.ask`; a module name `sleep` that a test can replace.
  `llm.RateLimited` (`.wait_seconds`), `llm.ModelDown`, `llm.BadReply`, `llm.KeyRefused`, `llm.OverDailyLimit` are all `llm.LLMError`.
  The second model: `llm.ask(..., model=llm.SECOND, providers=llm.SECOND_PROVIDERS)`.
- `app/agent/loop.py` must reach three things by these names, because the given evals replace them: `resilience.ask`
  (after `from app import resilience`), `mcp_tools.connected` (after `from app.agent import mcp_tools`), and the prompt as
  the module constant `SYSTEM`.
- The loop's new ways to stop: `model_unavailable`, `system_down` (both saved as `paused`, with an audit row `needs_a_person`),
  `going_in_circles`.
- `app/executor.py`: `slack.real()` says whether the receiver is the real Slack; `slack.post_message(channel, text, action_id)` raises
  `RateLimited`, `Refused`, `NotAllowed` or `NoAnswer`. New statuses: `unknown`, `failed`, `withdrawn`.
- The platform action `assess` in `app/main.py` returns a dict with `run_id`, `from_turn`, `outcome`, `recommendation`,
  `policy_reasons`, `stopped`, `error`, `cost_usd`, `seconds`. `given/cloud/rehearse.py` reads `from_turn`.
- The executor writes to the audit log why it put an action down, with `{"error": ...}` when a receiver said why.
  `given/send_real.py` prints that.
- `app/mcp/token_check.py`: `TokenCheck(public_key, issuer, me)` with `async verify_token(token)`; `needs(scope, token)`.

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
- Attack the rules: `docker compose exec app python -m evals.attack`
- The same folders several times: `docker compose exec app python -m evals.repeat`
- Tests and recordings: `docker compose exec app python -m evals.regress`
- The new ways in: `docker compose exec app python -m evals.attack ways people`
- Faults: `docker compose exec app python -m evals.faults`
- Red team: `docker compose exec app python -m evals.redteam`
