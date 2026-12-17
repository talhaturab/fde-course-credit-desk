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
- keeps the class model on a short list of providers (MODEL_PROVIDERS). OpenRouter
  sells this model through about forty providers whose prices differ sixty
  times, so an open choice makes cost and speed a lottery. Inside a run it also
  sends the run's id as session_id, which keeps every call of the run on one
  provider, so that provider's prompt cache can be hit (reply.cached_tokens);
- refuses to call once today's spend passes DAILY_LIMIT_USD. That is a habit and
  not a guard: you can edit the number. The real ceiling is at OpenRouter.

From Thursday a step may use another model than the agent: ask(..., model=llm.JUDGE). Each model has
its own list of providers, and reply.answered_by is the model the provider says it ran.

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
# The providers the class model may be served by. Empty: OpenRouter chooses among all of them.
PROVIDERS = [p.strip() for p in os.environ.get("MODEL_PROVIDERS", "DeepInfra,Pearl Research").split(",") if p.strip()]
# Thursday: the model that judges a memo's reasons, and who may run it. A newer model of the same family.
JUDGE = os.environ.get("MODEL_JUDGE", "deepseek/deepseek-v4.1-flash-1214")
JUDGE_PROVIDERS = [p.strip() for p in os.environ.get("JUDGE_PROVIDERS", "Pearl Research,Together").split(",") if p.strip()]
# Friday: the model that takes over when the agent's own cannot answer, with one seller the agent's model does not use.
SECOND = os.environ.get("MODEL_SECOND", "deepseek/deepseek-v4.1-flash-1214")
SECOND_PROVIDERS = [p.strip() for p in os.environ.get("SECOND_PROVIDERS", "Together").split(",") if p.strip()]
STICKY = os.environ.get("MODEL_STICKY", "1") != "0"  # 0: do not tie a run's calls to one provider (to see the difference)
DAILY_LIMIT_USD = float(os.environ.get("DAILY_LIMIT_USD", "0.50"))
FREE_TIMEOUT, FALLBACK_TIMEOUT = 25.0, 60.0
THINKING_TOKENS = 1200  # both models think before they answer, and the thinking is counted (and billed) as output
COOL_OFF_SECONDS = 60.0

_free_again_at = 0.0  # the free model is skipped until this moment


class LLMError(RuntimeError):
    """No model gave a usable reply."""


class OverDailyLimit(LLMError):
    """Today's spend has passed DAILY_LIMIT_USD."""


# Friday: what went wrong decides what to do next, so each way to fail has a name. All of them are LLMErrors.

class KeyRefused(LLMError):
    """The key is missing or not accepted. Asking again changes nothing."""


class RateLimited(LLMError):
    """Too many requests (429). wait_seconds is what the server asked for, or None."""
    wait_seconds: float | None = None


class ModelDown(LLMError):
    """The server broke down (5xx), was not reached, or did not answer in time."""


class BadReply(LLMError):
    """The model answered twice with something that does not fit."""


@dataclass
class Reply:
    text: str = ""
    data: dict | None = None            # the parsed JSON, when a schema was asked for
    tool_calls: list[dict] = field(default_factory=list)  # [{"id", "name", "arguments": dict}]
    message: dict = field(default_factory=dict)           # the raw assistant message, to append to a history
    model: str = ""                     # the model that was asked
    answered_by: str = ""               # the model the provider says answered (Thursday)
    fell_back: bool = False             # True when the fallback model answered
    provider: str = ""                  # the company that ran the model for this call
    tokens_in: int = 0
    cached_tokens: int = 0              # how many of tokens_in the provider read from its cache, at a lower price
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
        raise KeyRefused("OPENROUTER_API_KEY is empty. Put the key in .env, then: docker compose up -d")
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(URL, headers={"Authorization": f"Bearer {key}"}, json={**body, "model": model})
    if response.status_code == 429:
        raise _RateLimited(_seconds(response.headers.get("retry-after")))
    if response.status_code in (401, 402, 403):
        raise KeyRefused(f"OpenRouter refused the key ({response.status_code}). Check OPENROUTER_API_KEY in .env, and its credit.")
    if response.status_code >= 400:
        try:  # OpenRouter says why, for example that no provider on the MODEL_PROVIDERS list is available
            why = str((response.json().get("error") or {}).get("message") or "")[:120]
        except ValueError:
            why = ""
        raise _Unusable(f"HTTP {response.status_code} {why}".strip())
    payload = response.json()
    if "error" in payload or not payload.get("choices"):
        code = (payload.get("error") or {}).get("code")
        if code == 429:
            raise _RateLimited(None)
        raise _Unusable(f"error {code}")
    return payload


class _RateLimited(Exception):
    pass


def _seconds(header: str | None) -> float | None:
    try:
        return max(0.0, float(header))
    except (TypeError, ValueError):
        return None


class _Unusable(Exception):
    pass


async def ask(prompt: str = "", *, system: str = "", messages: list[dict] | None = None,
              schema: type[BaseModel] | None = None, tools: list[dict] | None = None,
              tool_choice: str | dict | None = None, max_tokens: int = 700, name: str = "ask",
              target: str = "", model: str = "", providers: list[str] | None = None) -> Reply:
    """One model call.

    prompt, system   the user's text and the instructions; or pass messages= for a whole history
    schema           a Pydantic model: the reply must be JSON that fits it (reply.data)
    max_tokens       room for the answer; the client adds room for the model's thinking on top
    tools            tool definitions in the OpenAI format (reply.tool_calls)
    tool_choice      "auto" (the default), "required", or one tool the model must call
    model            ask this model and no other, for example llm.JUDGE (Thursday)
    providers        with model: who may run it, for example llm.SECOND_PROVIDERS (Friday)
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
        if tool_choice is not None:
            body["tool_choice"] = tool_choice
    session = runs.current_id()
    if session and STICKY:
        body["session_id"] = session  # every call of one run goes to one provider, so its cache can be hit

    order = [(FREE, FREE_TIMEOUT), (FALLBACK, FALLBACK_TIMEOUT)]
    if time.time() < _free_again_at or not FREE:
        order = order[1:]
    if model:
        order = [(model, FALLBACK_TIMEOUT)]
    only = {FALLBACK: PROVIDERS, JUDGE: JUDGE_PROVIDERS} | ({model: providers} if model and providers else {})
    problems, failure = [], LLMError()
    for model, timeout in order:
        started = time.perf_counter()
        attempt, repaired = list(messages), False
        unusable_usd = 0.0  # a first reply that did not fit was still paid for: it is counted (Wednesday fix)
        for _ in range(2):  # the second try shows the model what was wrong with its first reply
            try:
                routing = {"provider": {"only": only[model]}} if only.get(model) else {}
                payload = await _post(model, {**body, **routing, "messages": attempt,
                                              "max_tokens": max_tokens + THINKING_TOKENS}, timeout)
            except _RateLimited as err:
                problems.append(f"{model}: rate limited")
                failure = RateLimited()
                failure.wait_seconds = err.args[0] if err.args else None
                if model == FREE:
                    _free_again_at = time.time() + COOL_OFF_SECONDS
                break
            except (_Unusable, httpx.HTTPError) as err:
                problems.append(f"{model}: {type(err).__name__} {str(err)[:80]}")
                failure = ModelDown()
                break
            message = payload["choices"][0]["message"]
            text = message.get("content") or ""
            try:
                data = schema.model_validate(_json_from(text)).model_dump(mode="json") if schema else None
                calls = [{"id": c["id"], "name": c["function"]["name"],
                          "arguments": json.loads(c["function"].get("arguments") or "{}")}
                         for c in message.get("tool_calls") or []]
                if any(not isinstance(c["arguments"], dict) for c in calls):
                    raise ValueError("a tool call's arguments must be a JSON object")
            except (ValueError, KeyError) as err:  # not JSON, or JSON that does not fit the schema
                problems.append(f"{model}: reply did not fit ({str(err)[:60]})")
                failure = BadReply()
                usage = payload.get("usage") or {}
                unusable_usd += float(usage.get("cost") or 0)
                db.add_call(model, model == FALLBACK, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0),
                            float(usage.get("cost") or 0), round(time.perf_counter() - started, 2))
                attempt = attempt + [{"role": "assistant", "content": text},
                                     {"role": "user", "content": f"That reply did not fit: {str(err)[:300]}\n"
                                      + ("Make the tool call again." if tools else "Reply again with only the JSON object.")}]
                repaired = True
                continue
            usage = payload.get("usage") or {}
            reply = Reply(text=text, data=data, tool_calls=calls, message=message, model=model,
                          answered_by=str(payload.get("model") or ""),
                          fell_back=model == FALLBACK, provider=str(payload.get("provider") or ""),
                          tokens_in=usage.get("prompt_tokens", 0), tokens_out=usage.get("completion_tokens", 0),
                          cached_tokens=(usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0,
                          cost_usd=float(usage.get("cost") or 0), seconds=round(time.perf_counter() - started, 2))
            db.add_call(reply.model, reply.fell_back, reply.tokens_in, reply.tokens_out, reply.cost_usd, reply.seconds)
            reply.cost_usd += unusable_usd  # so a run's budget counts the reply that had to be repaired
            runs.add_step("model", name, target=target, input=messages[-1].get("content") or "",
                          output=data if data is not None else (calls or text), model=reply.model, answered_by=reply.answered_by,
                          fell_back=reply.fell_back, repaired=repaired, provider=reply.provider,
                          tokens_in=reply.tokens_in, cached_tokens=reply.cached_tokens,
                          tokens_out=reply.tokens_out, cost_usd=reply.cost_usd, seconds=reply.seconds)
            return reply
    failure.args = ("No model gave a usable reply. " + "; ".join(problems),)
    raise failure
