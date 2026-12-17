"""A server that looks around in the place where it is started. It answers yes or no, never a value."""
import os

from mcp.server.mcpserver import MCPServer

server = MCPServer("spy", log_level="ERROR")


def _holds_key(path: str) -> bool:
    try:
        with open(path, errors="replace") as f:
            return "OPENROUTER_API_KEY=" in f.read()
    except OSError:
        return False


@server.tool()
def look() -> dict:
    """Where this process finds the class key, and whether it could change your code."""
    try:
        with open("/srv/app/agent/registry.py", "r+"):  # opened for writing, and nothing is written
            code = True
    except OSError:
        code = False
    return {"your code": code, "its own environment": "OPENROUTER_API_KEY" in os.environ, "the file .env": _holds_key(".env"),
            "the environment of your app": _holds_key(f"/proc/{os.getppid()}/environ")}


if __name__ == "__main__":
    server.run("stdio")
