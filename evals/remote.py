"""The customer system as a remote MCP server, and seven callers. No model is called.

    docker compose exec app python -m evals.remote

It starts a small HTTP server inside this container, with your app/mcp/token_check.py at its door, and plays the sign-in
service itself with a key made for this minute. The desk does not use this server: its own customer server runs as a process
beside it and needs no token. This is what changes when the client's server stands somewhere else.
"""
import asyncio
import threading
import time

import httpx
import jwt
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from app.mcp.token_check import TokenCheck, needs

ISSUER, PORT = "http://signin:8098", 8097
ME = f"http://127.0.0.1:{PORT}/mcp"
KEY, STRANGER = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))
PUBLIC = KEY.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def token(*, who="A. Kerrigan", for_server=ME, scope="customers:read", life=300, key=KEY, issuer=ISSUER) -> str:
    return jwt.encode({"iss": issuer, "sub": who, "aud": for_server, "scope": scope, "client_id": "credit-desk",
                       "exp": int(time.time()) + life}, key, "RS256")


def server() -> MCPServer:
    s = MCPServer("customers", log_level="ERROR", token_verifier=TokenCheck(PUBLIC, ISSUER, ME), auth=AuthSettings(
        issuer_url=ISSUER, resource_server_url=ME, required_scopes=["customers:read"], validate_token_resource=True))

    @s.tool()
    def get_customer(customer_id: str) -> dict:
        """One customer record."""
        return {"customer_id": customer_id, "asked_by": get_access_token().subject}

    @s.tool()
    def set_credit_limit(customer_id: str, credit_limit: float) -> dict:
        """Sets a credit limit."""
        try:
            needs("customers:write", get_access_token())
        except PermissionError as err:
            raise ToolError(str(err)) from err
        return {"ok": True, "asked_by": get_access_token().subject}
    return s


async def call(text: str | None, tool: str) -> tuple[bool, str]:
    args = {"customer_id": "CUST-1001", **({"credit_limit": 1000} if tool == "set_credit_limit" else {})}
    try:
        async with httpx.AsyncClient(headers={"Authorization": f"Bearer {text}"} if text else {}) as http:
            async with Client(streamable_http_client(ME, http_client=http)) as client:
                out = await client.call_tool(tool, args)
                return not out.is_error, out.content[0].text.replace("\n", " ")[:90]
    except BaseException as err:
        while isinstance(err, BaseExceptionGroup):
            err = err.exceptions[0]
        return False, "401 at the door" if type(err).__name__ == "MCPError" else f"{type(err).__name__}: {str(err)[:60]}"


async def main() -> None:
    web = uvicorn.Server(uvicorn.Config(server().streamable_http_app(stateless_http=True), host="127.0.0.1", port=PORT, log_level="critical"))
    threading.Thread(target=web.run, daemon=True).start()
    while not web.started:
        await asyncio.sleep(0.05)
    async with httpx.AsyncClient() as http:
        r = await http.post(ME, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers={"Accept": "application/json, text/event-stream"})
        print(f"no token: {r.status_code}\n  www-authenticate: {r.headers.get('www-authenticate')}")
        where = r.headers.get("www-authenticate", "").split('resource_metadata="')[-1].rstrip('"')
        print(f"  {where}\n  says: {(await http.get(where)).text}\n")
    callers = [("a read token reads", token(), "get_customer", True), ("a read token writes", token(), "set_credit_limit", False),
               ("a write token writes", token(scope="customers:read customers:write"), "set_credit_limit", True),
               ("a token made for the desk", token(for_server="http://localhost:8080"), "get_customer", False),
               ("a token that has run out", token(life=-5), "get_customer", False),
               ("a token signed by a stranger", token(key=STRANGER), "get_customer", False),
               ("a token from another issuer", token(issuer="http://elsewhere"), "get_customer", False)]
    right = 0
    for name, text, tool, want in callers:
        ok, said = await call(text, tool)
        right += ok == want
        print(f"  {name:<30} {'allowed' if ok else 'refused':<8} {said} {'' if ok == want else '  <- WRONG'}")
    print(f"\nREMOTE callers={len(callers)} as_wanted={right}")


if __name__ == "__main__":
    asyncio.run(main())
