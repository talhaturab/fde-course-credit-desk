"""The desk answers only to its own name, and its write routes take only JSON from the desk itself. Given: do not edit.

Any web page open in your browser can send a request to 127.0.0.1, so a route that changes
something must refuse what a page on another site could send.
"""
import os

from fastapi.testclient import TestClient

from app.main import app

URL = "/desk/api/actions/ACT-none/approve"
BODY = {"approver": "A. Kerrigan", "seen_sha": "0"}
PORT = os.environ.get("APP_PORT", "8080")


def desk(host: str = "") -> TestClient:
    return TestClient(app, base_url=host or f"http://localhost:{PORT}")


def test_a_request_from_another_site_is_refused():
    assert desk().post(URL, json=BODY, headers={"Origin": "http://evil.example"}).status_code == 403


def test_a_form_or_plain_text_is_refused_even_when_it_holds_json():
    assert desk().post(URL, data=BODY).status_code == 415
    response = desk().post(URL, content='{"approver": "A. Kerrigan"}', headers={"Content-Type": "text/plain"})
    assert response.status_code == 415


def test_another_host_is_refused():
    # A name an attacker controls can be made to point at 127.0.0.1. The Host header still names it.
    assert desk(f"http://attacker.example:{PORT}").post(URL, json=BODY).status_code == 403


def test_json_from_the_desk_itself_reaches_the_gate():
    response = desk().post(URL, json=BODY, headers={"Origin": f"http://localhost:{PORT}"})
    assert response.status_code in (409, 501)  # 409: your gate refused this made-up action; 501: no app/gate.py yet


def test_reading_the_desk_under_another_name_is_refused():
    # DNS rebinding: a page on attacker.example makes its own name point at 127.0.0.1 and reads.
    assert desk(f"http://attacker.example:{PORT}").get("/desk/api/applications").status_code == 403
    assert desk().get("/desk/api/applications").status_code == 200
