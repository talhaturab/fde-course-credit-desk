"""The registry: schemas for the model, and call() that never raises."""
import asyncio

from pydantic import BaseModel

from app.agent.registry import Registry, ToolError
from app.policy import ALLOWED


def allow_all(actor, tool, args, state):
    return ALLOWED


class In(BaseModel):
    n: int


class Out(BaseModel):
    double: int


def make() -> Registry:
    registry = Registry(check=allow_all, offered=lambda actor, tool: True)  # these fake tools have no policy entry

    @registry.add("double", "Doubles a whole number.", In, Out)
    async def double(given: In) -> dict:
        if given.n == 13:
            raise ToolError("13 is not doubled here.")
        if given.n == 99:
            raise RuntimeError("the wire fell out")
        if given.n == 7:
            return {"double": "not a number"}  # a tool that breaks its own promise
        return {"double": given.n * 2}
    return registry


def call(name, arguments):
    return asyncio.run(make().call(name, arguments))


def test_schema_is_what_the_model_is_sent():
    schema = make().schemas()[0]["function"]
    assert schema["name"] == "double" and schema["parameters"]["required"] == ["n"]


def test_a_good_call():
    assert call("double", {"n": 4}) == {"ok": True, "result": {"double": 8}}


def test_an_unknown_tool_is_an_error_the_model_can_read():
    result = call("triple", {"n": 4})
    assert result["ok"] is False and "double" in result["error"]


def test_bad_arguments_come_back_named():
    result = call("double", {"n": "four"})
    assert result["ok"] is False and "n:" in result["error"]
    assert call("double", {})["ok"] is False


def test_a_tool_error_and_a_crash_both_come_back_as_data():
    assert call("double", {"n": 13}) == {"ok": False, "error": "13 is not doubled here."}
    assert "RuntimeError" in call("double", {"n": 99})["error"]


def test_a_wrong_output_is_caught_too():
    assert call("double", {"n": 7})["ok"] is False
