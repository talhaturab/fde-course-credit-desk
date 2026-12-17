"""Shared pieces for the Wednesday tests: an open run, and a memory space of each test's own."""
import uuid
from contextlib import contextmanager

import pytest

from given import runs


@contextmanager
def open_run(application_id: str = "APP-0001"):
    """Opens a run the way runs.run_design does, so runs.current_id() has a value."""
    run = {"run_id": "r_test" + uuid.uuid4().hex[:8], "design": "agent", "application_id": application_id,
           "steps": [], "_t0": 0.0}
    token = runs._current.set(run)
    try:
        yield run["run_id"]
    finally:
        runs._current.reset(token)


@pytest.fixture(autouse=True)
def own_memory(monkeypatch):
    monkeypatch.setenv("MEMORY_SPACE", "test-" + uuid.uuid4().hex[:8])


@pytest.fixture(autouse=True)
def leave_no_rows():
    """A test's drafts must not be sent by a real executor later: they are deleted after each test."""
    yield
    from given import db
    with db.connect() as conn:
        conn.execute("delete from actions where run_id like 'r_test%'")
        conn.execute("delete from run_state where run_id like 'r_test%'")
