"""The tool registry: every tool the agent may call, by name.

A tool is a function with a typed input and a typed output. The registry does four jobs,
so the loop does not have to know any tool:
- schemas()  the tool definitions sent to the model: only the tools the policy offers the agent;
- call()     asks the policy first, then checks the model's arguments, runs the function,
             checks what it returns;
- it writes each call to the run log, and each refusal to the audit log;
- it records what each call found in the run's state, which the policy reads.

call() never raises. Whatever goes wrong comes back as {"ok": False, "error": ...},
which the loop hands to the model as the tool's result, so the model can correct itself.
"""
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Awaitable, Callable

from pydantic import BaseModel, ValidationError

from app import audit, policy
from given import runs

ACTOR = "agent"  # set here, in code: never taken from the model's arguments
STATE: ContextVar[dict] = ContextVar("state", default={})  # Thursday: the state of the run whose tool is running,
#                                                            for a tool that must look at what the run has found


class ToolError(Exception):
    """A tool raises this when it cannot do what was asked. The message is written for the model."""


@dataclass
class Tool:
    name: str
    description: str
    input: type[BaseModel] | dict      # a Pydantic model, or a JSON schema (a tool from an MCP server)
    output: type[BaseModel] | None
    fn: Callable[[BaseModel | dict], Awaitable[BaseModel | dict]]


class Registry:
    def __init__(self, check=policy.check, offered=policy.offered, actor: str = ACTOR) -> None:
        self.actor = actor
        self.tools: dict[str, Tool] = {}
        self.check, self.offered = check, offered

    def add(self, name: str, description: str, input: type[BaseModel], output: type[BaseModel]):
        """Use as a decorator on an async function that takes the validated input."""
        def register(fn):
            self.tools[name] = Tool(name, description, input, output, fn)
            return fn
        return register

    def copy(self) -> "Registry":
        """A registry with the same tools, to which one run can add its MCP tools."""
        other = Registry(self.check, self.offered, self.actor)
        other.tools = dict(self.tools)
        return other

    def for_actor(self, actor: str) -> "Registry":
        """The same tools, offered to and called by another actor (Thursday's team). The code that builds
        the team names the actor; the model never does."""
        other = self.copy()
        other.actor = actor
        return other

    def schemas(self) -> list[dict]:
        out = []
        for t in self.tools.values():
            if not self.offered(self.actor, t.name):  # a tool the policy does not offer is never shown to the model
                continue
            parameters = t.input if isinstance(t.input, dict) else t.input.model_json_schema()
            out.append({"type": "function", "function": {"name": t.name, "description": t.description,
                                                         "parameters": parameters}})
        return out

    async def call(self, name: str, arguments: dict, state: dict | None = None) -> dict:
        state = state if state is not None else {}
        STATE.set(state)
        result = await self._call(name, arguments, state)
        arguments = result.pop("args", arguments)
        if not isinstance(arguments, dict):  # the form will have refused it; the log still needs something to show
            arguments = {"arguments": arguments}
        runs.add_step("tool", name, target=str(arguments.get("file") or arguments.get("name") or ""),
                      input=arguments, output=result, ok=result["ok"], args=arguments, actor=self.actor)
        if result["ok"]:
            state.setdefault("calls", []).append({"name": name, "args": arguments, "result": result["result"], "actor": self.actor})
        return result

    async def _call(self, name: str, arguments: dict, state: dict) -> dict:
        tool = self.tools.get(name)
        given = None
        if tool is not None and not isinstance(tool.input, dict):
            # Check the form first, so the policy reads the same typed values the tool will get:
            # a limit sent as the text "100000" is compared as the number 100000.
            try:
                given = tool.input.model_validate(arguments)
            except ValidationError as err:
                problems = "; ".join(f"{'.'.join(str(p) for p in e['loc']) or 'arguments'}: {e['msg']}" for e in err.errors())
                return {"ok": False, "error": f"The arguments do not fit {name}: {problems}"}
            arguments = given.model_dump(mode="json")
        result = await self._checked(name, tool, given, arguments, state)
        if given is not None and result["ok"]:
            result["args"] = arguments  # what the policy and the run's state record: the typed values
        return result

    async def _checked(self, name, tool, given, arguments, state) -> dict:
        verdict = self.check(self.actor, name, arguments if isinstance(arguments, dict) else {}, state)
        if not verdict.ok:  # before any tool runs: an unknown tool is refused here too, by default deny
            audit.record(self.actor, "policy_refused", state.get("application_id", ""),
                         {"tool": name, "reason": verdict.reason, "run_id": runs.current_id()})
            return {"ok": False, "error": f"Refused by policy ({verdict.reason}): {verdict.message}", "refused": verdict.reason}
        if tool is None:
            return {"ok": False, "error": f"There is no tool named {name!r}. The tools are: {', '.join(self.tools)}."}
        if given is None:  # an MCP tool: its server checks the arguments against its own schema
            try:
                return {"ok": True, "result": await tool.fn(arguments)}
            except ToolError as err:
                return {"ok": False, "error": str(err)}
            except Exception as err:
                return {"ok": False, "error": f"{name} failed: {type(err).__name__}: {err}"}
        try:
            returned = await tool.fn(given)
            checked = tool.output.model_validate(returned if isinstance(returned, dict) else returned.model_dump())
        except ToolError as err:
            return {"ok": False, "error": str(err)}
        except Exception as err:  # a bug or a system that is down: the run goes on, and the log shows it
            return {"ok": False, "error": f"{name} failed: {type(err).__name__}: {err}"}
        return {"ok": True, "result": checked.model_dump(mode="json")}
