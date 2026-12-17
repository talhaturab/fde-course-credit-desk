"""A recorded run, played back: the model's replies come off a tape, and everything else runs live.

    tape = Tape(case)
    log = await runs.run_design("agent", case["application_id"], run_id=db.new_eval_run("regress"), ask=tape.ask)
    differences(case, tape, drafts, log["error"])     -> [] when the code still does what it did

Tools, policy, drafts and the run's state are your own code of today. So a playback tests your code: free, the
same every time, in a second. It says nothing about the model, which is not asked. evals/regress.py runs it.
"""
import copy
import json

from given import llm

# The results that must not change, and the fields compared. Of every other tool: whether the call worked, and the
# policy's reason when it was refused. Notes, draft ids and the wording of a refusal may change.
FACTS = {"read_document": ("text",), "lookup_registry": ("found", "name", "status", "incorporated_on"),
         "check_sanctions": ("listed",), "compute_ratios": ("current_ratio", "gearing", "interest_cover", "limit_to_turnover")}


def _facts(tool: str, content: str) -> dict | None:
    """What one tool message says, cut to the fields that are compared. None for an old result that the loop has
    folded away: it was compared when it was new."""
    try:
        answer = json.loads(content)
    except ValueError:
        return None
    if not isinstance(answer, dict) or "ok" not in answer or answer.get("folded"):
        return None
    result = answer.get("result") or {}
    return {"ok": answer["ok"], "refused": answer.get("refused"), **{f: result.get(f) for f in FACTS.get(tool, ()) if answer["ok"]}}


class Tape:
    """Stands in for llm.ask. Hands out the recorded replies in order, whatever it is asked."""

    def __init__(self, case: dict) -> None:
        self.left = copy.deepcopy(case["replies"])
        self.recorded = case["results"]  # tool call id -> what the tool answered on the day
        self.names = {c["id"]: c["function"]["name"] for r in case["replies"] for c in r.get("tool_calls") or []}
        self.changed: dict[str, str] = {}

    async def ask(self, **asked) -> llm.Reply:
        self.compare(asked["messages"])
        if not self.left:
            raise RuntimeError("the code asked for one more reply than the recording holds")
        message = self.left.pop(0)
        if "raise" in message:  # a call that failed on the day fails again, in the same way
            raise {"LLMError": llm.LLMError, "OverDailyLimit": llm.OverDailyLimit}[message["raise"]](message["text"])
        calls = [{"id": c["id"], "name": c["function"]["name"], "arguments": json.loads(c["function"]["arguments"] or "{}")}
                 for c in message.get("tool_calls") or []]
        return llm.Reply(text=message.get("content") or "", message=message, tool_calls=calls, model="recording")

    def compare(self, messages: list[dict]) -> None:
        """Each tool result the loop is about to show the model, against the one recorded for the same call."""
        for m in messages:
            key = m.get("tool_call_id")
            if m["role"] != "tool" or key not in self.recorded:
                continue
            tool = self.names.get(key, "")
            now, then = _facts(tool, m["content"]), _facts(tool, self.recorded[key])
            if now is not None and then is not None and now != then:
                fields = [f for f in now.keys() | then.keys() if now.get(f) != then.get(f)]
                self.changed[key] = f"{tool} now answers " + ", ".join(
                    f"{f}={str(now.get(f))[:40]} (recorded: {str(then.get(f))[:40]})" for f in sorted(fields))


def differences(case: dict, tape: Tape, drafts: list[dict], error: str | None) -> list[str]:
    """Everything that is not as it was on the day. An empty list: the code passed."""
    out = list(tape.changed.values())
    if drafts != case["expect"]:
        out.append(f"the drafts differ: {json.dumps(drafts)[:300]}")
    if (error or "") != (case.get("error") or ""):
        out.append(f"the run ended with {error!r}, recorded: {case.get('error') or None!r}")
    if tape.left:
        out.append(f"{len(tape.left)} recorded replies were never asked for")
    return out
