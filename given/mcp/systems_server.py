"""The company registry and the sanctions list as an MCP server. Given: do not edit.

On Tuesday your agent called given/systems.py directly. Here the same two systems sit
behind the Model Context Protocol, as a client's real systems might: your app starts this
file as a subprocess and talks to it over its stdin and stdout.

    python -m given.mcp.systems_server        (your app starts it; you do not run it by hand)
    python -m given.show mcp                  lists its tools and calls one

It reads only data/registry.json and data/sanctions.json, and it writes nothing.
"""
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from given import systems

server = MCPServer("systems", log_level="WARNING")  # quiet on stderr: your terminal shows only problems


@server.tool()
def lookup_registry(registration_number: Annotated[str, Field(pattern=r"^\d{8}$", description=(
        "The company registration number: 8 digits, as printed on the application form."))]) -> dict:
    """The company registry's record for a registration number: the registered name, the status and the
    date of incorporation. found is false when the registry has no such number."""
    try:
        record = systems.registry_lookup(registration_number)
    except systems.SystemDown as err:
        raise ToolError(f"SYSTEM_DOWN: {err}") from err
    return {"found": False} if record is None else {"found": True, **record}


@server.tool()
def check_sanctions(name: Annotated[str, Field(min_length=2, description=(
        "One name, exactly as written in the folder: a company or a person."))]) -> dict:
    """Whether one name is on the sanctions list. One name for each call. Only listed=true is a match:
    a similar name is not."""
    try:
        entry = systems.sanctions_check(name)
    except systems.SystemDown as err:
        raise ToolError(f"SYSTEM_DOWN: {err}") from err
    return {"listed": entry is not None, "entry": entry}


if __name__ == "__main__":
    server.run("stdio")
