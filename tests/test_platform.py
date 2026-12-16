"""Given tests: the three routes the cloud runtimes call. Run: docker compose exec app pytest"""
from fastapi.testclient import TestClient

from app.main import app


def test_ping_is_healthy():
    with TestClient(app) as client:
        response = client.get("/ping")
    assert response.status_code == 200
    assert response.json() == {"status": "Healthy"}


def test_readiness_needs_the_database():
    with TestClient(app) as client:
        response = client.get("/readiness")
    assert response.status_code == 200
    assert response.json()["ready"] is True


def test_invocations_runs_an_action():
    with TestClient(app) as client:
        response = client.post("/invocations", json={"action": "echo", "text": "hello"},
                               headers={"x-agent-session-id": "s-1"})
    assert response.status_code == 200
    assert response.json()["result"] == {"you_sent": {"action": "echo", "text": "hello"}}
    assert response.json()["session"] == "s-1"


def test_invocations_names_the_known_actions():
    with TestClient(app) as client:
        response = client.post("/invocations", json={"action": "nope"})
    assert response.status_code == 400
    assert "echo" in response.json()["detail"]


def test_invocations_refuses_what_a_web_page_could_send():
    # A page on another site may post text/plain without asking the browser first; JSON it may not.
    with TestClient(app) as client:
        assert client.post("/invocations", content='{"action": "echo"}', headers={"Content-Type": "text/plain"}).status_code == 415
        assert client.post("/invocations", json={"action": "echo"}, headers={"Origin": "http://evil.example"}).status_code == 403


def test_a_failed_run_names_the_error_inside_a_group():
    # An MCP connection wraps any error raised while it is open in an ExceptionGroup.
    from given.runs import _causes
    group = ExceptionGroup("unhandled errors in a TaskGroup", [ExceptionGroup("inner", [RuntimeError("the daily limit")])])
    assert [str(e) for e in _causes(group)] == ["the daily limit"]
