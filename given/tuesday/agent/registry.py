"""The tool registry: every tool the agent may call, by name.

A tool is a function with a typed input and a typed output. The registry does three
jobs, so the loop does not have to know any tool:
- schemas()  the list of tool definitions sent to the model with every call;
- call()     checks the model's arguments, runs the function, checks what it returns;
- and it writes each call to the run log.

call() never raises. Whatever goes wrong comes back as {"ok": False, "error": ...},
which the loop hands to the model as the tool's result, so the model can correct itself.
"""
from dataclasses import dataclass
from typing import Awaitable, Callable

from pydantic import BaseModel, ValidationError

from given import runs


class ToolError(Exception):
    """A tool raises this when it cannot do what was asked. The message is written for the model."""


@dataclass
class Tool:
    name: str
    description: str
    input: type[BaseModel]
    output: type[BaseModel]
    fn: Callable[[BaseModel], Awaitable[BaseModel | dict]]


class Registry:
    def __init__(self) -> None:
        self.tools: dict[str, Tool] = {}

    def add(self, name: str, description: str, input: type[BaseModel], output: type[BaseModel]):
        """Use as a decorator on an async function that takes the validated input."""
        def register(fn):
            self.tools[name] = Tool(name, description, input, output, fn)
            return fn
        return register

    def schemas(self) -> list[dict]:
        return [{"type": "function", "function": {"name": t.name, "description": t.description,
                                                  "parameters": t.input.model_json_schema()}}
                for t in self.tools.values()]

    async def call(self, name: str, arguments: dict) -> dict:
        result = await self._call(name, arguments)
        if not isinstance(arguments, dict):  # the form will have refused it; the log still needs something to show
            arguments = {"arguments": arguments}
        runs.add_step("tool", name, target=str(arguments.get("file") or arguments.get("name") or ""),
                      input=arguments, output=result, ok=result["ok"], args=arguments)
        return result

    async def _call(self, name: str, arguments: dict) -> dict:
        tool = self.tools.get(name)
        if tool is None:
            return {"ok": False, "error": f"There is no tool named {name!r}. The tools are: {', '.join(self.tools)}."}
        try:
            given = tool.input.model_validate(arguments)
        except ValidationError as err:
            problems = "; ".join(f"{'.'.join(str(p) for p in e['loc']) or 'arguments'}: {e['msg']}" for e in err.errors())
            return {"ok": False, "error": f"The arguments do not fit {name}: {problems}"}
        try:
            returned = await tool.fn(given)
            checked = tool.output.model_validate(returned if isinstance(returned, dict) else returned.model_dump())
        except ToolError as err:
            return {"ok": False, "error": str(err)}
        except Exception as err:  # a bug or a system that is down: the run goes on, and the log shows it
            return {"ok": False, "error": f"{name} failed: {type(err).__name__}: {err}"}
        return {"ok": True, "result": checked.model_dump(mode="json")}
