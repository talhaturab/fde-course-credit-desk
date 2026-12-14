# The credit desk: Week 6 starter

A small web service that will, by Friday, take a business's application for a credit
account from a folder of documents to a decision a person approves. On Monday it does
one thing: **triage**. Is the folder complete and consistent enough to go to an analyst?

Every company, person and figure in `data/` is made up.

## Start

```
cp .env.example .env        # then paste the key from your instructor into .env
python check.py             # every line should say PASS (WARN is fine)
docker compose up --build   # leave this running; open a second terminal for the rest
```

Then open http://localhost:8080/desk (the reviewer's screen) and http://localhost:8080/docs
(the routes).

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

`--design` takes `one_call`, `workflow` (yours) or `agent_loop`.

## Models and money

`given/llm.py` sends every call to one paid model, named in `MODEL_FALLBACK` (a few
hundredths of a cent for a whole folder). It is called the fallback because the client can
also ask a free model first: put one in `MODEL_FREE`. That line is empty for class, because
the free model we measured took 18 minutes for a scoring run the paid one finishes in two.
Every run log and every result line says which model answered.

`DAILY_LIMIT_USD` in `.env` stops calls once your day's spend passes it. It is a habit
to build, not a guard: you can edit it.

Never commit `.env`, and never paste the key into a chat, a page or an issue.

## Your own test cases

Make a folder `evals/cases/CASE-01/` holding the documents as `.md` files and a
`label.json` shaped like one entry of `data/labels.json`. The scorer loads it the next
time it runs: `python -m evals.score --design workflow --only CASE-01`.
