# Rules for the coding agent in this repository

You are helping a student build a credit desk's triage, one small file at a time.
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
5. **Never edit `given/`, `data/` or `evals/score.py`.** They are the fixed parts.
   You may add folders under `evals/cases/`.
6. **Never read, print or write the contents of `.env`.**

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

## Commands

Everything runs inside the container.

- Tests: `docker compose exec app pytest -q`
- One document: `docker compose exec app python -m given.show classify APP-0001 accounts_p2.md`
- One folder: `docker compose exec app python -m given.show triage APP-0001`
- Score: `docker compose exec app python -m evals.score --design workflow`
- One application: add `--only APP-0004`
