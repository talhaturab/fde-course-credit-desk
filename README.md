# The credit desk: Week 6 starter

A small web service that will, by Friday, take a business's application for a credit
account from a folder of documents to a decision a person approves. On Monday it does
one thing: **triage**. Is the folder complete and consistent enough to go to an analyst?
On Tuesday you write an **agent loop** of your own, with tools, a budget and a sandbox,
and it takes a folder from triage to a recommendation.

Every company, person and figure in `data/` is made up.

## Start

```
cp .env.example .env        # then paste the key from your instructor into .env
python check.py             # every line should say PASS (WARN is fine)
docker compose up --build   # leave this running; open a second terminal for the rest
```

Then open http://localhost:8080/desk (the reviewer's screen) and http://localhost:8080/docs
(the routes).

## Tuesday: update, then check

If you cloned the starter with git:

```
git pull
docker compose up -d
```

If git refuses because a given file was changed on your laptop: `git stash`, `git pull`,
`git stash pop`.

If you downloaded a ZIP on Monday: download today's ZIP, unzip it beside your old folder,
and from inside the new folder run `python update.py ../your-old-folder`. Then run
`docker compose up -d` in your old folder. Your `app/`, `.env`, tests and cases are not touched.

Then, either way:

```
docker compose ps                    # three services: app, db, sandbox
docker compose exec app pytest -q    # Monday's tests and the sandbox's tests pass
```

No working triage from Monday? `docker compose exec app python -m given.monday.adopt`
copies Monday's finished one into `app/triage/` without overwriting any file of yours.

| Given on Tuesday: do not edit | You write on Tuesday |
| --- | --- |
| the `sandbox` service in `compose.yaml`, `given/sandbox/` | `app/agent/tools.py`: eight tools, each with typed input and output |
| `given/systems.py`, `data/registry.json`, `data/sanctions.json`: the made-up registry and sanctions list | `app/agent/registry.py`: the tool registry |
| `data/credit_policy.md`, `data/assessment_labels.json` | `app/agent/loop.py`: the loop, its stop rules, its error handling |
| `evals/score_agent.py`: tool calling and the recommendation | `app/agent/budget.py`, `app/agent/context.py` |
| `given/monday/`: Monday's finished triage | `tests/test_tools.py`, `test_registry.py`, `test_loop.py`, `test_budget.py` |
| `tests/test_sandbox_given.py`: what code in the sandbox cannot do | `app/clouds/bedrock_call.py`, `app/clouds/foundry_call.py` |

| To | Run |
| --- | --- |
| See one tool call as it travels | `docker compose exec app python -m given.show wire` |
| Run your agent on one folder | `docker compose exec app python -m given.show assess APP-0001` |
| See what entered the context in the newest run | `docker compose exec app python -m given.show context` |
| Score your agent on the 20 applications | `docker compose exec app python -m evals.score_agent` |
| Score Monday's finished workflow | `docker compose exec app python -m evals.score --design workflow_given` |
| Run one piece of Python in the sandbox | `docker compose exec app python -m given.show box "print(2 + 2)"` |
| Prove the sandbox's limits | `docker compose exec app pytest tests/test_sandbox_given.py -q` |

Documents stay as text files this week.

## What is given, and what you write

| Given: do not edit | You write |
| --- | --- |
| `Dockerfile`, `compose.yaml`, `check.py` | `app/triage/classify.py` |
| `given/platform.py`: `/ping`, `/readiness`, `/invocations` | `app/triage/route.py` |
| `given/llm.py`: the model client | `app/triage/checks.py` |
| `given/db.py`, `given/runs.py`: the database and the run log | `app/triage/workflow.py` |
| `given/desk.py`: the reviewer's screen | your routes in `app/main.py` |
| `given/designs/`: one call, and a free agent loop | `tests/test_routes.py`, `tests/test_classify.py`, `tests/test_checks.py` |
| `data/`: 20 applications, their labels, the triage rules | your own cases in `evals/cases/` |
| `evals/score.py`: the scorer | |

`AGENTS.md` holds the rules your coding agent follows here. Read it before you ask the
agent for anything.

## Commands

All of them run inside the container, so they work the same on every laptop.

| To | Run |
| --- | --- |
| Run the tests | `docker compose exec app pytest -q` |
| Score a design on the 20 applications | `docker compose exec app python -m evals.score --design one_call` |
| Score one application | add `--only APP-0004` |
| Try your classifier on one document | `docker compose exec app python -m given.show classify APP-0001 accounts_p2.md` |
| Triage one folder and list the steps | `docker compose exec app python -m given.show triage APP-0001` |
| Triage one application over HTTP | `curl -X POST localhost:8080/applications/APP-0001/triage` |
| See the server's log | `docker compose logs -f app` |
| Stop everything | `docker compose down` (add `-v` to also delete the database) |

`--design` takes `one_call`, `workflow` (yours), `agent_loop`, and from Tuesday
`workflow_given` (Monday's finished workflow) and `agent` (yours).

## Models and money

`given/llm.py` sends every call to one paid model, named in `MODEL_FALLBACK` (a few
hundredths of a cent for a whole folder). It is called the fallback because the client can
also ask a free model first: put one in `MODEL_FREE`. That line is empty for class, because
the free model we measured took 18 minutes for a scoring run the paid one finishes in two.
Every run log and every result line says which model answered.

The model is sold by about forty providers at prices sixty times apart. The client
names the few it may use (`MODEL_PROVIDERS`), and inside a run it keeps every call on one
of them, so that provider's prompt cache can be hit. `python -m given.show context` shows
how many of a run's tokens were read from the cache.

`DAILY_LIMIT_USD` in `.env` stops calls once your day's spend passes it. It is a habit
to build, not a guard: you can edit it.

Never commit `.env`, and never paste the key into a chat, a page or an issue.

## Your own test cases

Make a folder `evals/cases/CASE-01/` holding the documents as `.md` files and a
`label.json` shaped like one entry of `data/labels.json`. The scorer loads it the next
time it runs: `python -m evals.score --design workflow --only CASE-01`.
