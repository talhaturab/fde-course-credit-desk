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
    with connect() as conn:
        conn.execute("insert into runs (id, design, application_id, log) values (%s, %s, %s, %s)",
                     (log["run_id"], log["design"], log["application_id"], json.dumps(log)))


def latest_runs(application_id: str) -> list[dict]:
    """The newest run of each design for one application."""
    with connect() as conn:
        rows = conn.execute("select distinct on (design) log from runs where application_id = %s "
                            "order by design, at desc", (application_id,)).fetchall()
    return [r["log"] for r in rows]


def latest_outcomes() -> dict[str, dict]:
    """application id -> the newest run's design, outcome and reason, for the desk's queue."""
    with connect() as conn:
        rows = conn.execute("select distinct on (application_id) application_id, design, log->'result' as result "
                            "from runs order by application_id, at desc").fetchall()
    return {r["application_id"]: {"design": r["design"], **(r["result"] or {})} for r in rows}
