"""The model client. Every model call in the credit desk goes through ask().

    reply = await ask("Which kind of document is this? ...", schema=MyPydanticModel)
    reply.data      # the reply as a dict, when you passed a schema
    reply.model     # which model answered
    reply.cost_usd  # what the call cost

What it does for you:
- asks MODEL_FALLBACK, the paid model the class uses. If MODEL_FREE names a
  free model, it asks that one first, and the paid one when the free one is
  rate-limited, slow, down, or replies with something that is not the JSON you
  asked for. After a rate limit it leaves the free model alone for a while;
- writes every call to the database with its model, tokens, dollars and seconds,
  and adds it to the open run's log (given/runs.py);
- refuses to call once today's spend passes DAILY_LIMIT_USD. That is a habit and
  not a guard: you can edit the number. The real ceiling is at OpenRouter.

It never prints or logs the key.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field

import httpx
from pydantic import BaseModel

from given import db, runs

URL = "https://openrouter.ai/api/v1/chat/completions"
FREE = os.environ.get("MODEL_FREE", "")  # empty: no free model is asked
FALLBACK = os.environ.get("MODEL_FALLBACK", "deepseek/deepseek-v4.1-flash-1017")
DAILY_LIMIT_USD = float(os.environ.get("DAILY_LIMIT_USD", "0.50"))
FREE_TIMEOUT, FALLBACK_TIMEOUT = 25.0, 60.0
THINKING_TOKENS = 1200  # both models think before they answer, and the thinking is counted (and billed) as output
COOL_OFF_SECONDS = 60.0

_free_again_at = 0.0  # the free model is skipped until this moment


class LLMError(RuntimeError):
    """No model gave a usable reply."""


class OverDailyLimit(LLMError):
    """Today's spend has passed DAILY_LIMIT_USD."""


@dataclass
class Reply:
    text: str = ""
    data: dict | None = None            # the parsed JSON, when a schema was asked for
    tool_calls: list[dict] = field(default_factory=list)  # [{"id", "name", "arguments": dict}]
    message: dict = field(default_factory=dict)           # the raw assistant message, to append to a history
    model: str = ""
    fell_back: bool = False             # True when the fallback model answered
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0


def _json_from(text: str) -> dict:
    """The JSON object in a model's reply, with or without a ```json fence around it."""
    text = text.strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in the reply")
    return json.loads(text[start:end + 1])


async def _post(model: str, body: dict, timeout: float) -> dict:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        raise LLMError("OPENROUTER_API_KEY is empty. Put the key in .env, then: docker compose up -d")
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(URL, headers={"Authorization": f"Bearer {key}"}, json={**body, "model": model})
    if response.status_code == 429:
        raise _RateLimited()
    if response.status_code == 401:
        raise LLMError("OpenRouter refused the key (401). Check OPENROUTER_API_KEY in .env.")
    if response.status_code >= 400:
        raise _Unusable(f"HTTP {response.status_code}")
    payload = response.json()
    if "error" in payload or not payload.get("choices"):
        code = (payload.get("error") or {}).get("code")
        if code == 429:
            raise _RateLimited()
        raise _Unusable(f"error {code}")
    return payload


class _RateLimited(Exception):
    pass


class _Unusable(Exception):
    pass


async def ask(prompt: str = "", *, system: str = "", messages: list[dict] | None = None,
              schema: type[BaseModel] | None = None, tools: list[dict] | None = None,
              max_tokens: int = 700, name: str = "ask", target: str = "") -> Reply:
    """One model call.

    prompt, system   the user's text and the instructions; or pass messages= for a whole history
    schema           a Pydantic model: the reply must be JSON that fits it (reply.data)
    max_tokens       room for the answer; the client adds room for the model's thinking on top
    tools            tool definitions in the OpenAI format (reply.tool_calls)
    name, target     how the step is labelled in the run log, e.g. name="classify", target="tax_return.md"
    """
    global _free_again_at
    if db.spent_today() >= DAILY_LIMIT_USD:
        raise OverDailyLimit(f"Today's model spend has reached ${DAILY_LIMIT_USD:.2f} (DAILY_LIMIT_USD in .env).")

    if messages is None:
        messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    body: dict = {"messages": messages, "max_tokens": max_tokens, "temperature": 0}
    if schema is not None:
        body["response_format"] = {"type": "json_object"}
        messages = messages[:-1] + [{**messages[-1], "content": str(messages[-1]["content"]) +
                                     "\n\nReply with one JSON object and nothing else. Do not return the schema itself: return an "
                                     "object whose fields fit this JSON schema.\n"
                                     + json.dumps(schema.model_json_schema())}]
        body["messages"] = messages
    if tools:
        body["tools"] = tools

    order = [(FREE, FREE_TIMEOUT), (FALLBACK, FALLBACK_TIMEOUT)]
    if time.time() < _free_again_at or not FREE:
        order = order[1:]
    problems = []
    for model, timeout in order:
        started = time.perf_counter()
        attempt, repaired = list(messages), False
        for _ in range(2):  # the second try shows the model what was wrong with its first reply
            try:
                payload = await _post(model, {**body, "messages": attempt, "max_tokens": max_tokens + THINKING_TOKENS}, timeout)
            except _RateLimited:
                problems.append(f"{model}: rate limited")
                if model == FREE:
                    _free_again_at = time.time() + COOL_OFF_SECONDS
                break
            except (_Unusable, httpx.HTTPError) as err:
                problems.append(f"{model}: {type(err).__name__} {str(err)[:80]}")
                break
            message = payload["choices"][0]["message"]
            text = message.get("content") or ""
            try:
                data = schema.model_validate(_json_from(text)).model_dump(mode="json") if schema else None
                calls = [{"id": c["id"], "name": c["function"]["name"],
                          "arguments": json.loads(c["function"].get("arguments") or "{}")}
                         for c in message.get("tool_calls") or []]
            except (ValueError, KeyError) as err:  # not JSON, or JSON that does not fit the schema
                problems.append(f"{model}: reply did not fit ({str(err)[:60]})")
                attempt = attempt + [{"role": "assistant", "content": text},
                                     {"role": "user", "content": f"That reply did not fit: {str(err)[:300]}\n"
                                      "Reply again with only the JSON object."}]
                repaired = True
                continue
            usage = payload.get("usage") or {}
            reply = Reply(text=text, data=data, tool_calls=calls, message=message, model=model,
                          fell_back=model == FALLBACK,
                          tokens_in=usage.get("prompt_tokens", 0), tokens_out=usage.get("completion_tokens", 0),
                          cost_usd=float(usage.get("cost") or 0), seconds=round(time.perf_counter() - started, 2))
            db.add_call(reply.model, reply.fell_back, reply.tokens_in, reply.tokens_out, reply.cost_usd, reply.seconds)
            runs.add_step("model", name, target=target, input=messages[-1].get("content") or "",
                          output=data if data is not None else (calls or text), model=reply.model,
                          fell_back=reply.fell_back, repaired=repaired, tokens_in=reply.tokens_in,
                          tokens_out=reply.tokens_out, cost_usd=reply.cost_usd, seconds=reply.seconds)
            return reply
    raise LLMError("No model gave a usable reply. " + "; ".join(problems))
