"""What the two cloud scripts share. Standard library only: they run on your laptop, outside the container."""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class Cloud:
    """Prints every command with what it makes. Without --run that is all it does."""

    def __init__(self, run: bool) -> None:
        self.run, self.n = run, 0

    def say(self, text: str) -> None:
        print(f"\n# {text}")

    def do(self, why: str, *cmd: str, secret: dict | None = None, flag: str = "", ok_to_fail: bool = False, stdin: str = "") -> str:
        """secret: values that go through a file only you can read, and are shown as ***. Returns what the command printed."""
        self.n += 1
        shown = " ".join(f"'{c}'" if any(x in c for x in ' {}"$&') else c for c in cmd) + (f" {flag}***" if secret is not None else "")
        print(f"\n{self.n}. {why}\n   {shown}")
        if not self.run:
            return ""
        path = None
        try:
            if secret is not None:
                handle, path = tempfile.mkstemp(suffix=".json")  # made readable by you alone
                with os.fdopen(handle, "w") as f:
                    f.write(secret["raw"] if "raw" in secret else json.dumps(secret))
                cmd = (*cmd, *(flag + path).split(" ", 1)) if " " in flag else (*cmd, flag + path)
            done = subprocess.run(list(cmd), capture_output=True, text=True, input=stdin or None)
        finally:
            if path:
                os.unlink(path)
        if done.returncode and not ok_to_fail:
            print(done.stderr.strip()[-800:])
            sys.exit("   That command failed, and the script stops here. What it has made so far still costs money: run the same script with: down --run")
        return done.stdout.strip() if not done.returncode else ""

    def wait(self, why: str, check, minutes: int = 25) -> None:
        print(f"   waiting: {why}")
        if not self.run:
            return
        end = time.time() + minutes * 60
        while time.time() < end:
            if check():
                return
            time.sleep(15)
        sys.exit("   It took too long. Look at the cloud's console, and do not forget: down --run")


def settings() -> dict:
    """.env, read on your laptop. The values are never printed."""
    lines = (ROOT / ".env").read_text().splitlines() if (ROOT / ".env").exists() else []
    return {k.strip(): v.strip() for k, _, v in (l.partition("=") for l in lines if "=" in l and not l.startswith("#"))}


def start(doc: str) -> tuple[str, Cloud]:
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what not in ("up", "call", "down") or set(sys.argv[2:]) - {"--run"}:
        sys.exit(doc)
    run = "--run" in sys.argv[2:]
    print("This creates and deletes real things in your cloud account." if run else "Nothing is run. These are the commands, in order. Add --run to run them.")
    return what, Cloud(run)
