"""The customer system as an MCP server: two tools to read a record, one to change it.

Started by the app as a subprocess (stdio). It calls the fake customer system over HTTP;
FAKES_URL is the only setting it is given. The write tool is used by the executor only:
the agent's registry never offers it to the model (see app/policy.py).
"""
import logging
import os
from typing import Annotated

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

URL = os.environ.get("FAKES_URL", "http://fakes:8099")
server = MCPServer("customers", log_level="WARNING")
logging.getLogger("httpx").setLevel(logging.WARNING)  # no line per request on stderr


def _get(path: str, **params) -> dict:
    try:
        response = httpx.get(URL + path, params=params, timeout=10)
    except httpx.HTTPError as err:
        raise ToolError(f"The customer system did not answer: {err}") from err
    if response.status_code == 404:
        raise ToolError(response.json().get("detail", "not found"))
    response.raise_for_status()
    return response.json()


@server.tool()
def find_customer(registration_number: Annotated[str, Field(pattern=r"^\d{8}$")]) -> dict:
    """The customer record for a company registration number: customer_id, name, credit_limit and status."""
    return _get("/customers", registration_number=registration_number)


@server.tool()
def get_customer(customer_id: Annotated[str, Field(pattern=r"^CUST-\d{4}$")]) -> dict:
    """The customer record for one customer id, for example CUST-1001."""
    return _get(f"/customers/{customer_id}")


@server.tool()
def set_credit_limit(customer_id: Annotated[str, Field(pattern=r"^CUST-\d{4}$")],
                     credit_limit: Annotated[float, Field(ge=0)],
                     idempotency_key: str | None = None) -> dict:
    """Sets a customer's credit limit. Pass the action's id as idempotency_key: the same key twice changes
    the record once, so a request sent again after a lost answer is harmless."""
    headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
    try:
        response = httpx.put(URL + f"/customers/{customer_id}/credit_limit", json={"credit_limit": credit_limit},
                             headers=headers, timeout=10)
    except httpx.HTTPError as err:
        raise ToolError(f"The customer system did not answer: {err}") from err
    if response.status_code >= 400:
        raise ToolError(f"Refused ({response.status_code}): {response.text[:200]}")
    return response.json()


if __name__ == "__main__":
    server.run("stdio")
