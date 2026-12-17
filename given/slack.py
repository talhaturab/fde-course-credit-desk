"""The real Slack: one message, sent once, with no second try. Given: do not edit.

Only the container named sender (compose.yaml) holds a Slack token, so only there is real() true. The app, the agent, the
evals and the MCP servers have no token to send with.

    out = post_message("#credit-desk", "APP-0009: recommend decline ...", "ACT-1a2b3c")    -> {"ts": "..."}

It raises one of four things, and the difference matters:
    NotAllowed     this code refused before anything was sent: a wrong channel, or today's cap is reached
    RateLimited    Slack said "not now", and says how long to wait (.wait_seconds). Nothing was posted
    Refused        Slack said no. Nothing was posted
    NoAnswer       nobody knows: the line was cut, it took too long, or Slack itself broke down in the middle

Slack documents no idempotency key for this call. We pass a client_msg_id made from the action's id, because on 18 December
2026 a second post with the same one returned the first message again, also ten minutes later. Slack does not promise that.
"""
from __future__ import annotations

import os
import uuid

import httpx

from given import crash, db

URL = "https://slack.com/api/chat.postMessage"
DESK_CHANNEL = "#credit-desk"  # the name in the drafts; the one real channel behind it is in .env
MOST_A_DAY = 12                # real messages from one desk in one day, whatever any setting says
TIMEOUT = 10.0


class SlackError(RuntimeError):
    pass


class NotAllowed(SlackError):
    pass


class Refused(SlackError):
    pass


class NoAnswer(SlackError):
    pass


class RateLimited(SlackError):
    def __init__(self, wait_seconds: float):
        super().__init__(f"Slack asks us to wait {wait_seconds:.0f} seconds")
        self.wait_seconds = wait_seconds


def real() -> bool:
    return bool(os.environ.get("SLACK_BOT_TOKEN", "").strip())


def plain(text: str) -> str:
    """Slack reads <...> as a link, a mention or a call to everybody in the channel. Text from a folder may do none of these."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def sent_today() -> int:
    with db.connect() as conn:
        return conn.execute("select count(*) as n from slack_posts where at::date = now()::date").fetchone()["n"]


def post_message(channel: str, text: str, action_id: str) -> dict:
    token, target = os.environ.get("SLACK_BOT_TOKEN", "").strip(), os.environ.get("SLACK_CHANNEL_ID", "").strip()
    if not token or not target:
        raise NotAllowed("SLACK_BOT_TOKEN and SLACK_CHANNEL_ID are not both set in .env")
    if channel != DESK_CHANNEL or not target.startswith(("C", "G")):  # a U... here would be a direct message to a person
        raise NotAllowed(f"this desk posts to {DESK_CHANNEL} only")
    if sent_today() >= MOST_A_DAY:
        raise NotAllowed(f"{MOST_A_DAY} real messages today is this desk's limit")
    with db.connect() as conn:  # counted before it is sent: a message nobody heard back about counts too
        conn.execute("insert into slack_posts (action_id) values (%s)", (action_id,))
    body = {"channel": target, "text": f"{plain(text)}\n_{plain(os.environ.get('DESK_NAME') or 'a student')}'s desk, {action_id}_",
            "client_msg_id": str(uuid.uuid5(uuid.NAMESPACE_URL, "credit-desk/" + action_id)), "parse": "none", "link_names": False,
            "unfurl_links": False, "unfurl_media": False}
    try:
        answer = httpx.post(URL, json=body, headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
        crash.point("slack_answer")  # step 12 cuts the line here
    except (httpx.ConnectError, httpx.ConnectTimeout) as err:
        raise Refused(f"Slack was not reached ({type(err).__name__}), so nothing was posted") from None
    except httpx.HTTPError as err:
        raise NoAnswer(type(err).__name__) from None
    if answer.status_code == 429:
        raise RateLimited(float(answer.headers.get("retry-after") or 30))
    if answer.status_code >= 500:
        raise NoAnswer(f"HTTP {answer.status_code}")
    try:
        said = answer.json()
    except ValueError:
        raise NoAnswer("the answer was not JSON") from None
    if said.get("ok"):
        return {"ts": said["ts"]}
    if said.get("error") in ("fatal_error", "internal_error", "request_timeout", "service_unavailable"):
        raise NoAnswer(said["error"])  # Slack's page: "some aspect of the operation" may have succeeded
    if said.get("error") in ("ratelimited", "rate_limited"):
        raise RateLimited(float(answer.headers.get("retry-after") or 30))
    raise Refused(str(said.get("error")))
