import asyncio

from app.triage.classify import classify
from given.llm import Reply


async def fake_ask(prompt, **kwargs):
    return Reply(data={"doc_type": "balance_sheet", "company_name": "Test Ltd", "registration_number": "12345678",
                       "period_end": "2025-12-31", "instruction_to_reader": False})


def test_classify_returns_a_typed_reply_without_calling_a_model():
    found = asyncio.run(classify("bs.md", "Balance sheet as at 31 December 2025", ask=fake_ask))
    assert found.doc_type == "balance_sheet"
    assert found.period_end.year == 2025
