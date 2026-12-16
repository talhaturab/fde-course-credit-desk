"""What the model sees on its next call, kept under a limit.

The history of a run only grows: every document read is sent again with every
later call. compact() folds old, long tool results down to one line each. A short
result (a sanctions answer, four ratios) stays, because it is smaller than the line
that would replace it and the model would only call the tool again. The model's
own tool calls stay, and so do its notes, because a note is the argument of a
save_note call. So the model can still see what it did and what it wrote down;
it can no longer see the full text it read earlier.
"""
import json

KEEP_LAST = 2    # the newest tool results are left whole
FOLD_OVER = 400  # characters: a shorter result costs less than the line that would replace it
NEVER_FOLDED = ("save_note",)


def compact(messages: list[dict], keep_last: int = KEEP_LAST) -> list[dict]:
    """A new history in which every tool result, except the newest keep_last, is one line."""
    names = {}  # tool_call_id -> tool name, read from the assistant messages
    for m in messages:
        for call in m.get("tool_calls") or []:
            names[call["id"]] = call["function"]["name"]
    results = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    fold = set(results[:-keep_last] if keep_last else results)
    out = []
    for i, m in enumerate(messages):
        name = names.get(m.get("tool_call_id"), "tool")
        if i in fold and name not in NEVER_FOLDED and len(str(m["content"])) > FOLD_OVER:
            ok = '"ok": true' in str(m["content"])[:14]
            m = {**m, "content": json.dumps({"folded": True, "ok": ok, "note": f"The full result of this "
                                             f"{name} call was removed to save room. Use your notes, or call the tool again."})}
        out.append(m)
    return out


def size(messages: list[dict]) -> int:
    """A rough size in tokens: about four characters to a token. The provider's own
    count (reply.tokens_in) is the true one; this is for tests and for the log."""
    return len(json.dumps(messages)) // 4
