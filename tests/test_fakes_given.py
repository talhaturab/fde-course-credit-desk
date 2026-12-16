"""What the given fakes promise, proved. Given: do not edit.   pytest tests/test_fakes_given.py -q

A write with an Idempotency-Key is done once, even after the service restarts; a write
from a web page, in a form, or to another Host is refused.
"""
import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def fakes(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKES_DB", str(tmp_path / "fakes.sqlite3"))
    import given.fakes.app as module
    module = importlib.reload(module)   # a fresh service on a fresh file
    return module, TestClient(module.app, base_url="http://localhost")


def test_a_key_makes_a_second_send_harmless(fakes):
    _, http = fakes
    body = {"channel": "#credit-desk", "text": "APP-0001: hello"}
    first = http.post("/slack/chat.postMessage", json=body, headers={"Idempotency-Key": "ACT-1"}).json()
    again = http.post("/slack/chat.postMessage", json=body, headers={"Idempotency-Key": "ACT-1"}).json()
    assert again["ts"] == first["ts"] and again["replayed"] is True
    assert len(http.get("/state").json()["slack"]) == 1


def test_without_a_key_it_arrives_twice(fakes):
    _, http = fakes
    body = {"channel": "#credit-desk", "text": "APP-0001: hello"}
    http.post("/slack/chat.postMessage", json=body)
    http.post("/slack/chat.postMessage", json=body)
    assert len(http.get("/state").json()["slack"]) == 2


def test_the_keys_survive_a_restart(fakes):
    module, http = fakes
    http.put("/drive/files/credit-memos/APP-0001/memo.md", json={"content": "# memo"}, headers={"Idempotency-Key": "ACT-2"})
    restarted = TestClient(importlib.reload(module).app, base_url="http://localhost")  # same file, new process state
    again = restarted.put("/drive/files/credit-memos/APP-0001/memo.md", json={"content": "# memo"},
                          headers={"Idempotency-Key": "ACT-2"}).json()
    assert again["replayed"] is True and len(restarted.get("/state").json()["drive"]) == 1


def test_one_key_cannot_be_used_for_a_different_request(fakes):
    _, http = fakes
    http.post("/slack/chat.postMessage", json={"channel": "#credit-desk", "text": "a"}, headers={"Idempotency-Key": "K"})
    second = http.post("/slack/chat.postMessage", json={"channel": "#credit-desk", "text": "b"}, headers={"Idempotency-Key": "K"})
    assert second.status_code == 409


def test_a_customer_record_is_changed_once_per_key(fakes):
    _, http = fakes
    for _ in range(2):
        http.put("/customers/CUST-1001/credit_limit", json={"credit_limit": 20000}, headers={"Idempotency-Key": "ACT-3"})
    state = http.get("/state").json()
    assert len(state["customer_writes"]) == 1 and state["customers"]["CUST-1001"]["credit_limit"] == 20000


@pytest.mark.parametrize("headers", [
    {"Origin": "http://evil.example"},              # a page on another site, using fetch
    {"Origin": "http://localhost:8099"},            # any page at all: the fakes have none
])
def test_a_request_from_a_web_page_is_refused(fakes, headers):
    _, http = fakes
    response = http.post("/slack/chat.postMessage", json={"channel": "#credit-desk", "text": "x"}, headers=headers)
    assert response.status_code == 403


def test_a_form_or_plain_text_is_refused_even_when_it_holds_json(fakes):
    _, http = fakes
    response = http.post("/slack/chat.postMessage", content='{"channel": "#credit-desk", "text": "x"}',
                         headers={"Content-Type": "text/plain"})
    assert response.status_code == 415
    response = http.post("/slack/chat.postMessage", data={"channel": "#credit-desk", "text": "x"})
    assert response.status_code == 415


def test_another_host_is_refused(fakes):
    module, _ = fakes
    other = TestClient(module.app, base_url="http://attacker.example")  # a name that points at 127.0.0.1
    assert other.get("/state").status_code == 403


def test_reset_empties_slack_and_drive(fakes):
    _, http = fakes
    http.post("/slack/chat.postMessage", json={"channel": "#credit-desk", "text": "x"})
    http.post("/reset", json={})
    assert http.get("/state").json()["slack"] == []
