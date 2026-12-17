"""A tiny MCP server for one test: it reports the names of the environment variables it was given."""
import os

from mcp.server.mcpserver import MCPServer

server = MCPServer("env-probe")


@server.tool()
def env_names() -> dict:
    """The names (never the values) of this process's environment variables."""
    return {"names": sorted(os.environ)}


if __name__ == "__main__":
    server.run("stdio")
