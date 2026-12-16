"""Three thin calls to the fakes, for your executor. Given: do not edit.

Each takes the action's id as its idempotency key. Pass key=None to send without one
(the kill test does, to show what a key is worth). Each raises FakesError when the fake
refuses or cannot be reached.

    post_message("#credit-desk", "APP-0001: proceed ...", key="ACT-...")  -> {"ok", "ts", ...}
    put_file("credit-memos/APP-0001/memo.md", "# ...", key="ACT-...")     -> {"ok", "path", "version"}

The customer record is written through your MCP server (app/mcp/customers_server.py), which
calls set_credit_limit below from inside its own process.
"""
from __future__ import annotations

import os

import httpx

URL = os.environ.get("FAKES_URL", "http://fakes:8099")
TIMEOUT = 10.0  # seconds: shorter than any claim your executor holds


class FakesError(RuntimeError):
    pass


def _send(method: str, path: str, body: dict, key: str | None) -> dict:
    headers = {"Idempotency-Key": key} if key else {}
    try:
        response = httpx.request(method, URL + path, json=body, headers=headers, timeout=TIMEOUT)
    except httpx.HTTPError as err:
        raise FakesError(f"the fakes could not be reached at {URL}: {err}") from err
    if response.status_code >= 400:
        raise FakesError(f"{method} {path} was refused ({response.status_code}): {response.text[:200]}")
    return response.json()


def post_message(channel: str, text: str, key: str | None) -> dict:
    return _send("POST", "/slack/chat.postMessage", {"channel": channel, "text": text}, key)


def put_file(path: str, content: str, key: str | None) -> dict:
    return _send("PUT", "/drive/files/" + path, {"content": content}, key)


def set_credit_limit(customer_id: str, credit_limit: float, key: str | None) -> dict:
    return _send("PUT", f"/customers/{customer_id}/credit_limit", {"credit_limit": credit_limit}, key)


def find_customer(registration_number: str) -> dict | None:
    response = httpx.get(URL + "/customers", params={"registration_number": registration_number}, timeout=TIMEOUT)
    return None if response.status_code == 404 else response.raise_for_status().json()


def get_customer(customer_id: str) -> dict | None:
    response = httpx.get(URL + f"/customers/{customer_id}", timeout=TIMEOUT)
    return None if response.status_code == 404 else response.raise_for_status().json()


def state() -> dict:
    return httpx.get(URL + "/state", timeout=TIMEOUT).raise_for_status().json()


def reset() -> None:
    _send("POST", "/reset", {}, None)
