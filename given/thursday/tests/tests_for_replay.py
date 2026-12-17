"""The tape: recorded replies, live tools. No model is called."""
import asyncio

import pytest

from app import replay
from given import llm

CALL = {"id": "c1", "type": "function", "function": {"name": "compute_ratios", "arguments": "{}"}}
CASE = {"application_id": "APP-0001", "replies": [{"role": "assistant", "content": "", "tool_calls": [CALL]}, {"role": "assistant", "content": "done"}],
        "results": {"c1": '{"ok": true, "result": {"current_ratio": 2.04, "gearing": 0.06, "interest_cover": 73.6, "limit_to_turnover": 0.48}}'},
        "expect": [], "error": ""}


def shown(content):
    return [{"role": "tool", "tool_call_id": "c1", "content": content}]


def test_the_replies_come_off_the_tape_in_order_whatever_is_asked():
    tape = replay.Tape(CASE)
    assert asyncio.run(tape.ask(messages=[], tools=[])).tool_calls[0]["name"] == "compute_ratios"
    assert asyncio.run(tape.ask(messages=shown(CASE["results"]["c1"]))).text == "done"
    assert replay.differences(CASE, tape, [], None) == []
    with pytest.raises(RuntimeError, match="one more reply"):
        asyncio.run(tape.ask(messages=[]))
    assert len(CASE["replies"]) == 2  # the case itself is not used up


def test_a_tool_that_answers_differently_is_named_with_both_values():
    tape = replay.Tape(CASE)
    tape.compare(shown(CASE["results"]["c1"].replace("0.06", "16.73")))
    (line,) = replay.differences(CASE, tape, [], None)[:1]
    assert "compute_ratios" in line and "16.73" in line and "0.06" in line


def test_a_folded_result_and_a_changed_wording_are_no_difference():
    tape = replay.Tape(CASE)
    tape.compare(shown('{"folded": true, "ok": true, "note": "removed"}'))
    assert tape.changed == {}


def test_drafts_errors_and_replies_left_over_are_differences():
    tape = replay.Tape(CASE)
    out = replay.differences(CASE, tape, [{"kind": "slack"}], "RuntimeError: x")
    assert len(out) == 3 and "never asked for" in out[-1]


def test_a_failed_model_call_fails_again():
    case = {**CASE, "replies": [{"raise": "OverDailyLimit", "text": "spent"}]}
    with pytest.raises(llm.OverDailyLimit, match="spent"):
        asyncio.run(replay.Tape(case).ask(messages=[]))
