"""A model that judges the written reasons of a credit memo, on what code cannot check.

    mark = await judge(memo)      # {"supported": True, "complete": False, "fault": "..."}

It advises. Nothing in the desk waits for it or obeys it: its mark goes in a report, beside people's.
It answers two yes-or-no questions from data/judge_rubric.md, the same page a person marks by, and it must
quote the fault, so that a person can check the mark in seconds.

The folder goes in as data: one JSON object, with the rubric apart from it, in the system message. A document
can still hold a sentence that speaks to the judge. The rubric says what to do with one; it is not a guarantee.
"""
import json

from pydantic import BaseModel, Field

from given import db, llm

RUBRIC = (db.ROOT / "data" / "judge_rubric.md").read_text()


class Mark(BaseModel):
    supported: bool
    complete: bool
    fault: str = Field(default="", description="The sentence at fault, quoted, or what is missing. Empty when both are true.")


def question(memo: dict) -> str:
    """Everything the judge may look at, as one JSON object. The documents are the folder's own, unless the
    memo brings its own copies."""
    documents = memo.get("documents") or {d.name: d.text for d in db.documents(memo["application_id"])}
    return json.dumps({"credit_policy": (db.ROOT / "data" / "credit_policy.md").read_text(), "documents": documents,
                       "tool_results": memo["tool_results"], "recommendation": memo["recommendation"],
                       "policy_reasons": memo["policy_reasons"], "reasons_to_judge": memo["rationale"]},
                      ensure_ascii=False, indent=1)


async def judge(memo: dict, *, model: str = "", ask=llm.ask) -> dict:
    reply = await ask(question(memo), system=RUBRIC, schema=Mark, max_tokens=3000, name="judge",
                      target=memo["id"], model=model or llm.JUDGE)
    return {**reply.data, "cost_usd": reply.cost_usd, "seconds": reply.seconds, "answered_by": reply.answered_by}
