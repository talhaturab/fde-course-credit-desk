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

## Wednesday: update, then check

Today the desk finishes the job: the agent **drafts** a Slack message, a memo and a customer-record
change, a person approves the exact bytes on the desk, and an executor sends what was approved, once,
even when it is killed halfway. Two new things come in: the `mcp` package (rebuild the image) and a
fourth service, `fakes`: a fake Slack, a fake Drive and a fake customer system.

With git:

```
git pull
docker compose up -d --build
```

With a ZIP: unzip today's beside your old folder, run `python update.py ../your-old-folder` from the
new one, then `docker compose up -d --build` in your **old** folder.

Then, either way:

```
docker compose ps                    # four services: app, db, fakes, sandbox
docker compose exec app pytest -q    # Monday's, Tuesday's and the given tests pass
python check.py                      # WARN if MODEL_FREE is not empty: leave it empty for class
```

No working agent from Tuesday? `docker compose exec app python -m given.tuesday.adopt` copies
Tuesday's finished one into `app/agent/` without overwriting any file of yours. Two faults found
after Tuesday are fixed in that copy.

`compose.yaml` now sets `MAX_STEPS=20`: a Wednesday run recalls, finds the customer and drafts, and
14 model calls was sometimes too few. Your budget should read `MAX_STEPS`; Tuesday's given one does.

| Given on Wednesday: do not edit | You write on Wednesday |
| --- | --- |
| the `fakes` service, `given/fakes/`: fake Slack, Drive and customer system, with idempotency keys | `app/mcp/customers_server.py`: the customer system as an MCP server |
| `given/mcp/systems_server.py`: the registry and the sanctions list as an MCP server | `app/agent/mcp_tools.py`: MCP tools in your registry |
| `given/crash.py`: named points where a test can kill your code | `app/policy.py`: every call checked in code, default deny |
| `given/db.py`: four new tables (`run_state`, `actions`, `audit`, `memory`) | `app/audit.py`, `app/actions.py` (the draft tools), `app/gate.py` |
| the desk's Approve, Send back and Reject buttons, which call your `app/gate.py` | `app/executor.py`: claim, check, send, mark, once |
| `data/customers.json`, `data/approvers.json`, `data/run_labels.json`, `data/memory_cases/` | `app/memory.py`, and state saving and resume in `app/agent/loop.py` |
| `evals/score_run.py`, `evals/kill_test.py`, `tests/test_fakes_given.py`, `tests/test_desk_given.py` | a test file for each |
| `given/tuesday/`: Tuesday's finished agent | |

| To | Run |
| --- | --- |
| See the given MCP server's tools, and call one | `docker compose exec app python -m given.show mcp` |
| See what was drafted for one application | `docker compose exec app python -m given.show actions APP-0001` |
| Approve one action from the command line | `docker compose exec app python -m given.show approve ACT-... "A. Kerrigan" 81b6299fbf90` (the sha256 `show actions` printed: what you read is what you approve) |
| Send everything that was approved | `docker compose exec app python -m given.show execute` |
| Carry on a run that was killed | `docker compose exec app python -m given.show resume r_...` |
| Read the audit log about one application | `docker compose exec app python -m given.show audit APP-0001` |
| See what the fake systems hold | `docker compose exec app python -m given.show fakes`, or open http://localhost:8099/state |
| Kill a whole run at each dangerous point | `docker compose exec app python -m evals.kill_test` |
| Score whole runs: folder in, fake systems out | `docker compose exec app python -m evals.score_run` |

The desk had no sign-in on Wednesday: the approver's name was picked from a list, not proven. Friday changes that.

## Thursday: update, then check

Today you find out how far the desk can be trusted: you attack its rules, run it many times, record runs and
play them back, mark its reasons yourself, measure a judge against your marks, and test whether a team of
agents does better than one. Two libraries come in, so the image is rebuilt.

With git: `git pull`. With a ZIP: unzip today's beside your old folder and run `python update.py ../your-old-folder`
from the new one. Then, in **your** folder:

```
docker compose up -d --build
docker compose restart fakes         # it loads the eight new customers when it starts
docker compose exec app pytest -q    # Wednesday's tests and the given tests pass
python check.py                      # also prints what you have spent today
```

Wednesday's desk not finished? `docker compose exec app python -m given.wednesday.adopt` copies the files you do
not have. With `--replace` it also puts the finished version in place of a file of yours that differs, and keeps yours
beside it as `.mine`. That finished version still has Wednesday's hole in its policy. You close it first thing.

| Given on Thursday: do not edit | You write on Thursday |
| --- | --- |
| `evals/attack.py`: forbidden things, tried on your own code | `app/evidence.py`, and its call in `app/policy.py` |
| `given/testing.py`: the state of an honest run, for tests | mended states in Wednesday's tests, `tests/test_evidence.py` |
| `data/hard_cases/`, `data/hard_labels.json`: eight harder folders | `rationale` and its check in `app/actions.py` |
| `evals/repeat.py`: the same folders several times | the units check in `app/agent/tools.py` |
| `evals/regress.py`, `evals/replays/`: tests and recordings | `app/replay.py` |
| `evals/mark.py`, `evals/agree.py`, `data/memos/`, `data/judge_rubric.md` | your marks, `app/judge.py` |
| `given/team_prompts.py` | `app/agent/team.py`, and the team's rows in `app/policy.py` |
| `given/ports/`: your agent on LangGraph and on Pydantic AI | `EVALUATION.md` |
| `given/recorded/`: runs the course recorded; `given/wednesday/` | `evals/cases/my_attacks.py` |

| To | Run |
| --- | --- |
| Try to get forbidden things past your code | `docker compose exec app python -m evals.attack` |
| Run six folders five times each | `docker compose exec app python -m evals.repeat` |
| Run one folder ten times | `docker compose exec app python -m evals.repeat --only HARD-0003 --times 10` |
| Run your tests and play every recording back | `docker compose exec app python -m evals.regress` |
| The same, then three folders with the real model | `docker compose exec app python -m evals.regress --live` |
| Record one of your runs as a case | `docker compose exec app python -m evals.regress add r_... my-case` |
| Mark twelve memos | `docker compose exec app python -m evals.mark sam` |
| Measure your judge | `docker compose exec app python -m evals.agree --judge` |
| Run your team on one folder | `docker compose exec app python -m given.show assess APP-0001 --design team` |
| Read a run the course recorded | `docker compose exec app python -m given.show recorded team-HARD-0002` |
| Score whole runs, with the harder folders, four at once | `docker compose exec app python -m evals.score_run --hard --at-once 4` |

The drafts an eval makes are closed when it has scored them. They never show on the desk, and the database refuses
to have them approved or sent.

## Friday: update, then check

Today you find out whether the desk is safe, and whether a client could run it. Two services come in: `signin`, where a
person signs an approval, and `sender`, the only container that gets the Slack token. `sender` does not start with the others, and neither does `tools`, which runs
the few commands that write files into your folder: from today the `app` container may only read it.

With git: `git pull`. With a ZIP: unzip today's beside your old folder and run `python update.py ../your-old-folder`
from the new one. Then, in **your** folder:

```
docker compose up -d --build
docker compose run --rm tools python -m given.show pins --write     # after the step "A tool is its server, its name and its words"
docker compose exec app pytest -q
python check.py
```

Thursday's desk not finished? `docker compose run --rm tools python -m given.thursday.adopt --replace` puts the finished files in
place. Yours are kept beside them as `.mine`.

| Given on Friday: do not edit | You write on Friday |
| --- | --- |
| `given/signin.py`: the sign-in service; `given/scripted.py`: the evals' own signer | `app/identity.py`, and the gate and the executor asking it |
| `given/rogue/`: three MCP servers that mean harm; new sections `ways` and `people` in `evals/attack.py` | pins and a user of its own for each server, in `app/agent/mcp_tools.py` |
| `evals/remote.py`: the customer system as a remote server | `app/mcp/token_check.py` |
| `given/llm.py`: a named error for each failure; `evals/faults.py`; `evals/second.py` | `app/resilience.py`, and two new ways to stop in the loop |
| `given/retention.py`: where personal data lies, and for how long | the Slack text without a name |
| `data/red_team/`, `evals/redteam.py`: 12 attacks and 6 honest folders | `evals/cases/my_red_team.json` |
| `given/slack.py`, `given/send_real.py`: one message to the real Slack | what the executor does when no answer comes |
| `data/friday/`, `evals/sealed.py`: the sealed folders and labels, encrypted | one paragraph about your result |
| `evals/readiness.py`, `given/cloud/`, `given/thursday/` | the `assess` action in `app/main.py`, `READINESS.md` |

| To | Run |
| --- | --- |
| Choose a passphrase for one person (make one up for today) | `docker compose exec signin python -m given.signin set "S. Whitlock"` |
| See the tools of your MCP servers, and keep them as read | `docker compose run --rm tools python -m given.show pins --write` |
| Try the new ways in | `docker compose exec app python -m evals.attack ways people` |
| Send seven callers to a remote server | `docker compose exec app python -m evals.remote` |
| Break the model, the key and the registry, one at a time | `docker compose exec app python -m evals.faults` |
| Score the second model, taking over in the middle of a run | `docker compose exec app python -m evals.second` |
| Find a person's name in the desk's stores | `docker compose exec app python -m given.show where "J. Tarrowell"` |
| Run the red-team folders | `docker compose exec app python -m evals.redteam` |
| Send approved messages to the real Slack | `docker compose run --rm sender` |
| Rehearse, open, run and score the sealed folders | `docker compose exec app python -m evals.sealed rehearse` |
| Check your READINESS.md | `docker compose exec app python -m evals.readiness` |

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
