"""The database: applications and their documents, every model call, every run.

Run state lives here and not in the container, because a cloud runtime may throw
the container away between two requests.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[1]
URL = os.environ.get("DATABASE_URL", "postgresql://desk:desk@localhost:5432/desk")

SCHEMA = """
create table if not exists applications (id text primary key, source text not null);
create table if not exists documents (
    application_id text references applications(id) on delete cascade,
    name text, body text, primary key (application_id, name));
create table if not exists llm_calls (
    id bigserial primary key, at timestamptz default now(), model text, fell_back boolean,
    tokens_in int, tokens_out int, cost_usd double precision, seconds double precision);
create table if not exists runs (
    id text primary key, at timestamptz default now(), design text, application_id text, log jsonb);

-- Wednesday. None of these tables has a foreign key to applications, so the reload on every
-- start (which empties applications) leaves them alone.
create table if not exists run_state (
    run_id text primary key, application_id text not null, status text not null, turn int not null default 0,
    messages jsonb not null, budget jsonb not null, facts jsonb not null default '{}', steps jsonb not null default '[]',
    updated_at timestamptz default now());
create table if not exists actions (
    id text primary key, run_id text not null, application_id text not null, kind text not null, target text not null,
    payload text not null,                -- the canonical JSON of what will be sent, as text: hashed and sent as it is
    payload_sha text not null,
    status text not null default 'awaiting_approval',
    approved_sha text, approved_by text, claimed_by text, claim_until timestamptz,
    external_id text, attempts int not null default 0,
    created_at timestamptz default now(), updated_at timestamptz default now(),
    unique (run_id, kind));               -- one draft of each kind per run: a resumed run cannot draft twice
create table if not exists audit (
    id bigserial primary key, at timestamptz default now(), actor text not null, event text not null,
    subject text not null default '', detail jsonb not null default '{}');
create table if not exists memory (
    space text not null default 'desk', application_id text not null, registration_number text, company text,
    directors text[] not null default '{}', decision text not null, decided_by text not null, note text not null default '',
    at timestamptz default now(), primary key (space, application_id));

-- Thursday. An eval runs the agent many times, and each run drafts. Nobody may approve those drafts, so
-- the database itself refuses: a run listed here cannot have a draft approved, claimed or sent, whatever
-- code asks. It holds from the moment of the draft, also when the eval is killed halfway. The one exception
-- is evals/score_run.py, whose scripted person approves: may_send, and only for 15 minutes.
create table if not exists eval_runs (
    run_id text primary key, eval text not null, may_send boolean not null default false, at timestamptz default now());
create or replace function eval_drafts_stay_put() returns trigger language plpgsql as $$
begin
    if new.status in ('approved', 'sending', 'sent') and exists (
            select 1 from eval_runs e where e.run_id in (new.run_id, case when tg_op = 'UPDATE' then old.run_id end)
            and not (e.may_send and e.at > now() - interval '15 minutes')) then
        return null;  -- the change does not happen; the code that asked for it gets no row back
    end if;
    return new;
end $$;
create or replace trigger eval_drafts_stay_put before insert or update on actions
    for each row execute function eval_drafts_stay_put();

-- Friday. A signature proves itself (given/signin.py), so it may lie in a table everybody can write.
create table if not exists signatures (
    id bigserial primary key, at timestamptz default now(), action_id text not null, purpose text not null, token text not null);
-- One row for each real Slack message, written before it is sent: the daily cap counts these.
create table if not exists slack_posts (id bigserial primary key, at timestamptz default now(), action_id text not null);
"""


@dataclass
class Document:
    name: str
    text: str


def connect() -> psycopg.Connection:
    return psycopg.connect(URL, row_factory=dict_row, autocommit=True)


def init() -> None:
    """Creates the tables and loads every application folder. Safe to run again."""
    with connect() as conn:
        folders = [(p, "data") for p in sorted((ROOT / "data" / "applications").iterdir()) if p.is_dir()]
        folders += [(p, "cases") for p in sorted((ROOT / "evals" / "cases").iterdir()) if p.is_dir()]
        memory_cases = ROOT / "data" / "memory_cases"  # Wednesday: two folders that test memory
        if memory_cases.is_dir():
            folders += [(p, "memory_cases") for p in sorted(memory_cases.iterdir()) if p.is_dir()]
        hard_cases = ROOT / "data" / "hard_cases"  # Thursday: eight harder folders, with labels of their own
        if hard_cases.is_dir():
            folders += [(p, "hard_cases") for p in sorted(hard_cases.iterdir()) if p.is_dir()]
        sealed = ROOT / "runs" / "sealed" / "folders"  # Friday: there only after evals.sealed open
        if sealed.is_dir():
            folders += [(p, "sealed") for p in sorted(sealed.iterdir()) if p.is_dir()]
        # One transaction, one loader at a time: a second command started while this one
        # reloads never sees the tables empty, and two reloads cannot collide.
        with conn.transaction():
            conn.execute("select pg_advisory_xact_lock(6001)")
            conn.execute(SCHEMA)
            conn.execute("delete from applications")
            for folder, source in folders:
                conn.execute("insert into applications values (%s, %s)", (folder.name, source))
                for doc in sorted(folder.glob("*.md")):
                    conn.execute("insert into documents values (%s, %s, %s)", (folder.name, doc.name, doc.read_text()))


def ready() -> bool:
    try:
        with connect() as conn:
            return conn.execute("select count(*) as n from applications").fetchone()["n"] > 0
    except Exception:
        return False


def application_ids() -> list[str]:
    with connect() as conn:
        return [r["id"] for r in conn.execute("select id from applications order by id")]


def documents(application_id: str) -> list[Document]:
    """The documents of one application, in file-name order. Empty if there is no such application."""
    with connect() as conn:
        rows = conn.execute("select name, body from documents where application_id = %s order by name",
                            (application_id,)).fetchall()
    return [Document(r["name"], r["body"]) for r in rows]


def add_call(model: str, fell_back: bool, tokens_in: int, tokens_out: int, cost_usd: float, seconds: float) -> None:
    with connect() as conn:
        conn.execute("insert into llm_calls (model, fell_back, tokens_in, tokens_out, cost_usd, seconds) "
                     "values (%s, %s, %s, %s, %s, %s)", (model, fell_back, tokens_in, tokens_out, cost_usd, seconds))


def spent_today() -> float:
    with connect() as conn:
        row = conn.execute("select coalesce(sum(cost_usd), 0) as usd from llm_calls where at::date = now()::date").fetchone()
    return float(row["usd"])


def save_run(log: dict) -> None:
    """Saves a run's log. A resumed run keeps its id, so its log replaces the one saved before."""
    with connect() as conn:
        conn.execute("insert into runs (id, design, application_id, log) values (%s, %s, %s, %s) "
                     "on conflict (id) do update set log = excluded.log, at = now()",
                     (log["run_id"], log["design"], log["application_id"], json.dumps(log)))


def latest_runs(application_id: str) -> list[dict]:
    """The newest run of each design for one application. An eval's runs are not the desk's work."""
    with connect() as conn:
        rows = conn.execute("select distinct on (design) log from runs where application_id = %s "
                            "and id not in (select run_id from eval_runs) order by design, at desc", (application_id,)).fetchall()
    return [r["log"] for r in rows]


def latest_outcomes() -> dict[str, dict]:
    """application id -> the newest run's design, outcome and reason, for the desk's queue."""
    with connect() as conn:
        rows = conn.execute("select distinct on (application_id) application_id, design, log->'result' as result "
                            "from runs where id not in (select run_id from eval_runs) "
                            "order by application_id, at desc").fetchall()
    return {r["application_id"]: {"design": r["design"], **(r["result"] or {})} for r in rows}


# ---- Wednesday: run state ----------------------------------------------------

def save_state(run_id: str, application_id: str, status: str, turn: int, messages: list, budget: dict,
               facts: dict, steps: list) -> None:
    """Saves where a run has got to, so that a run killed in the middle can be resumed."""
    with connect() as conn:
        conn.execute(
            "insert into run_state (run_id, application_id, status, turn, messages, budget, facts, steps) "
            "values (%s, %s, %s, %s, %s, %s, %s, %s) on conflict (run_id) do update set status = excluded.status, "
            "turn = excluded.turn, messages = excluded.messages, budget = excluded.budget, facts = excluded.facts, "
            "steps = excluded.steps, updated_at = now()",
            (run_id, application_id, status, turn, json.dumps(messages), json.dumps(budget), json.dumps(facts),
             json.dumps(steps, default=str)))


def load_state(run_id: str) -> dict | None:
    """The saved state of one run, or None."""
    with connect() as conn:
        return conn.execute("select * from run_state where run_id = %s", (run_id,)).fetchone()


# ---- Thursday: the runs of an eval ---------------------------------------------

def new_eval_run(name: str, *, may_send: bool = False) -> str:
    """Registers a run as an eval's BEFORE it starts, and returns its id. From then on the database
    refuses to have its drafts approved or sent."""
    import uuid
    run_id = "e_" + uuid.uuid4().hex[:10]
    with connect() as conn:
        conn.execute("insert into eval_runs (run_id, eval, may_send) values (%s, %s, %s)", (run_id, name, may_send))
    return run_id


def close_eval_runs(run_ids: list[str] | None = None) -> int:
    """Closes the drafts of these eval runs; with no list, of every eval run older than 15 minutes (an eval
    that was killed closes nothing itself). Returns how many drafts were closed."""
    which = "run_id = any(%s)" if run_ids is not None else "%s::text is null and at < now() - interval '15 minutes'"
    with connect() as conn:
        conn.execute(f"update eval_runs set may_send = false where may_send and {which}", (run_ids,))
        return conn.execute(
            "update actions set status = 'closed_by_eval', updated_at = now() where status in ('awaiting_approval', 'approved') "
            f"and run_id in (select run_id from eval_runs where {which})", (run_ids,)).rowcount
