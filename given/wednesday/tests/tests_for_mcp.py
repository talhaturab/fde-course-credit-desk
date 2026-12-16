"""MCP: the servers start, their read tools are offered, the write tool is not, and the key stays out."""
import asyncio
import os

from mcp import Client

from app.agent import mcp_tools
from app.agent.tools import REGISTRY


def test_the_model_is_offered_the_read_tools_and_never_the_write_tool():
    async def go():
        async with mcp_tools.connected(REGISTRY) as live:
            return {s["function"]["name"] for s in live.schemas()}
    offered = asyncio.run(go())
    assert {"lookup_registry", "check_sanctions", "find_customer"} <= offered
    assert "set_credit_limit" not in offered and "get_customer" not in offered  # get_customer has no policy entry


def test_an_mcp_tool_is_called_through_the_registry():
    async def go():
        async with mcp_tools.connected(REGISTRY) as live:
            return await live.call("lookup_registry", {"registration_number": "62431827"}, {"application_id": "APP-0001"})
    result = asyncio.run(go())
    assert result["ok"] and result["result"]["name"] == "Nethergrange Fasteners Ltd"


def test_a_server_never_receives_the_class_key():
    assert os.environ.get("OPENROUTER_API_KEY"), "this test means something only where the key is set"
    async def go():
        async with Client(mcp_tools.params("tests.env_probe_server")) as probe:
            return mcp_tools.result_of(await probe.call_tool("env_names", {}))["names"]
    names = asyncio.run(go())
    assert "OPENROUTER_API_KEY" not in names and "FAKES_URL" in names
