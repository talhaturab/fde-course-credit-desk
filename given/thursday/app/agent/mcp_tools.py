"""Tools from MCP servers, registered in the agent's registry like any other tool.

    async with connected(REGISTRY) as registry:   # one run: both servers started, their tools added
        ...registry.call("lookup_registry", {...})

Each server runs as a subprocess for the length of one run, and is stopped after it. A
server is handed only the settings named in ENV below, never the app's own environment, so
the class key does not reach it. Which of a server's tools the model may call is the policy's
decision (app/policy.py): a tool with no policy entry is neither shown nor callable.
"""
import json
import os
import sys
from contextlib import AsyncExitStack, asynccontextmanager

from mcp import Client, StdioServerParameters

from app.agent.registry import Registry, Tool, ToolError

SERVERS = {"systems": "given.mcp.systems_server", "customers": "app.mcp.customers_server"}


def env() -> dict:
    """The only settings a server process receives. The MCP SDK adds HOME, PATH and a few like them."""
    return {"FAKES_URL": os.environ.get("FAKES_URL", "http://fakes:8099")}


def params(module: str) -> StdioServerParameters:
    return StdioServerParameters(command=sys.executable, args=["-m", module], env=env(), cwd=os.getcwd())


def result_of(answer) -> dict:
    """An MCP tool result as a plain dict. The text content holds the JSON the tool returned."""
    if answer.is_error:
        raise ToolError(answer.content[0].text if answer.content else "the server reported an error")
    if answer.structured_content is not None:
        return answer.structured_content
    return json.loads(answer.content[0].text)


def _bind(client: Client, name: str):
    async def call(arguments: dict) -> dict:
        return result_of(await client.call_tool(name, arguments))
    return call


@asynccontextmanager
async def connected(base: Registry, servers: dict = SERVERS):
    registry = base.copy()
    async with AsyncExitStack() as stack:
        for module in servers.values():
            client = await stack.enter_async_context(Client(params(module)))
            for tool in (await client.list_tools()).tools:
                # the server's version replaces a local tool of the same name (lookup_registry, check_sanctions)
                registry.tools[tool.name] = Tool(tool.name, tool.description or "", tool.input_schema, None,
                                                 _bind(client, tool.name))
        yield registry


@asynccontextmanager
async def customers():
    """The customer server alone, for the executor."""
    async with Client(params(SERVERS["customers"])) as client:
        yield client
