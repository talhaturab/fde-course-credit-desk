"""The customer server on its own: it answers a read, and the same key twice changes the record once."""
import asyncio
import json
import sys
import uuid

from mcp import Client, StdioServerParameters

SERVER = StdioServerParameters(command=sys.executable, args=["-m", "app.mcp.customers_server"],
                               env={"FAKES_URL": "http://fakes:8099"})


def call(name: str, arguments: dict) -> dict:
    async def go():
        async with Client(SERVER) as client:
            answer = await client.call_tool(name, arguments)
            assert not answer.is_error, answer.content
            return json.loads(answer.content[0].text)
    return asyncio.run(go())


def test_find_customer_returns_the_record_for_a_registration_number():
    assert call("find_customer", {"registration_number": "62431827"})["customer_id"] == "CUST-1015"


def test_the_same_key_twice_changes_the_record_once():
    key = str(uuid.uuid4())
    first = call("set_credit_limit", {"customer_id": "CUST-1033", "credit_limit": 1000, "idempotency_key": key})
    again = call("set_credit_limit", {"customer_id": "CUST-1033", "credit_limit": 1000, "idempotency_key": key})
    assert again["replayed"] is True and again["version"] == first["version"]
