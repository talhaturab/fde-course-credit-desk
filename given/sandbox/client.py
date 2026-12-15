"""The app's half of code execution: hand code to the sandbox, wait, read what came back.

    result = await client.run("print(2 + 2)")
    result == {"stdout": "4\n", "stderr": "", "exit_code": 0, "timed_out": False, "truncated": False}

The job folder is the one path from model-written code back to the container that
holds the key, so everything read from it is treated as hostile:
- the app makes the job id itself and opens only the file with that name;
- the result is read as JSON, up to a size limit, and never run or imported;
- only the five expected fields are kept, each cut to a length.
"""
import asyncio
import json
import os
import stat
import time
import uuid
from pathlib import Path

JOBS = Path(os.environ.get("SANDBOX_JOBS", "/jobs"))
WAIT_SECONDS = 20.0         # the sandbox's own limit is 5 seconds a job; jobs queue one behind another
CODE_CHARS = 20_000
RESULT_BYTES = 256 * 1024   # 10,000 characters of each stream, written as JSON, at their longest
TEXT_CHARS = 10_000


class SandboxDown(RuntimeError):
    """The sandbox container is not running, or did not answer in time."""


def _read_result(path: Path) -> dict:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)  # a link is refused, not followed
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > RESULT_BYTES:
            raise SandboxDown("The sandbox wrote a result that is not a small plain file; it was not read.")
        raw = os.read(fd, RESULT_BYTES)
    finally:
        os.close(fd)
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except ValueError as err:
        raise SandboxDown(f"The sandbox wrote a result that is not JSON: {err}") from err
    exit_code = data.get("exit_code")
    return {"stdout": str(data.get("stdout", ""))[:TEXT_CHARS], "stderr": str(data.get("stderr", ""))[:TEXT_CHARS],
            "exit_code": exit_code if isinstance(exit_code, int) and not isinstance(exit_code, bool) else -1,
            "timed_out": data.get("timed_out") is True, "truncated": data.get("truncated") is True}


def run_blocking(code: str) -> dict:
    if len(code) > CODE_CHARS:
        raise ValueError(f"The code is {len(code)} characters; the limit is {CODE_CHARS}.")
    alive = JOBS / "alive"
    if not alive.exists() or time.time() - alive.stat().st_mtime > 10:
        raise SandboxDown("The sandbox is not running. Start it with: docker compose up -d")
    job = uuid.uuid4().hex
    waiting, result = JOBS / "in" / f"{job}.json", JOBS / "out" / f"{job}.json"
    tmp = waiting.with_suffix(".tmp")
    tmp.write_text(json.dumps({"code": code}))
    os.rename(tmp, waiting)  # the runner never sees a half-written job
    deadline = time.time() + WAIT_SECONDS
    while time.time() < deadline:
        if result.exists():
            try:
                return _read_result(result)
            finally:
                result.unlink(missing_ok=True)
        time.sleep(0.05)
    waiting.unlink(missing_ok=True)
    raise SandboxDown(f"The sandbox did not answer in {WAIT_SECONDS:.0f} seconds.")


async def run(code: str) -> dict:
    """Runs Python code in the sandbox. Raises SandboxDown when the sandbox cannot be reached."""
    return await asyncio.to_thread(run_blocking, code)
