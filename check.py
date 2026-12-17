"""Checks that this laptop is ready for Week 6.   python check.py

Standard library only, so it runs before anything is installed. It never prints your key.
"""
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
failed = False


def line(status: str, name: str, detail: str) -> None:
    global failed
    failed = failed or status == "FAIL"
    print(f"{status:<5} {name:<13} {detail}")


def run(*cmd: str) -> tuple[int, str]:
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return done.returncode, (done.stdout + done.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as err:
        return 1, str(err)


def env_file() -> dict:
    values = {}
    path = HERE / ".env"
    if path.exists():
        for raw in path.read_text().splitlines():
            if "=" in raw and not raw.lstrip().startswith("#"):
                key, _, value = raw.partition("=")
                values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def check_docker() -> None:
    if not shutil.which("docker"):
        return line("FAIL", "Docker", "not installed. Install Docker Desktop: https://docs.docker.com/get-started/get-docker/")
    code, _ = run("docker", "info")
    if code != 0:
        return line("FAIL", "Docker", "installed but not running. Open Docker Desktop and wait until it says it is running.")
    code, out = run("docker", "compose", "version", "--short")
    found = re.search(r"(\d+)\.(\d+)", out)
    if code != 0 or not found:
        return line("FAIL", "Docker", "`docker compose` is missing. Update Docker Desktop.")
    if (int(found[1]), int(found[2])) < (2, 20):
        return line("FAIL", "Docker", f"Compose {out} is older than 2.20. Update Docker Desktop.")
    line("PASS", "Docker", f"running, Compose {out.lstrip('v')}")


def check_python() -> None:
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    if sys.version_info >= (3, 11):
        line("PASS", "Python", version)
    else:
        line("WARN", "Python", f"{version} is older than 3.11. That is fine: everything else runs inside the container.")


def check_key(env: dict) -> None:
    if not (HERE / ".env").exists():
        return line("FAIL", "Key", "no .env file. Copy .env.example to .env and paste the key after OPENROUTER_API_KEY=")
    key = env.get("OPENROUTER_API_KEY", "")
    if not key:
        return line("FAIL", "Key", ".env has no key. Paste it after OPENROUTER_API_KEY= with no spaces.")
    request = urllib.request.Request("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            data = json.load(response).get("data", {})
    except urllib.error.HTTPError as err:
        return line("FAIL", "Key", f"OpenRouter refused the key ({err.code}). Paste it again, with no spaces or quotes.")
    except OSError:
        return line("FAIL", "Key", "could not reach openrouter.ai. Check the network.")
    free = data.get("free_model_daily_requests") or {}
    extra = f", free-model requests left today: {free['remaining']}" if "remaining" in free else ""
    line("PASS", "Key", f"accepted by OpenRouter ({len(key)} characters, not shown){extra}")


def check_free(env: dict) -> None:
    if env.get("MODEL_FREE"):
        line("WARN", "Free model", "MODEL_FREE is set. Class runs use the paid model only: leave MODEL_FREE= empty.")
    else:
        line("PASS", "Free model", "MODEL_FREE is empty: every call goes to the class model")


def check_agent() -> None:
    known = ["claude", "codex", "gemini", "cursor-agent", "aider", "opencode", "copilot", "amp"]
    found = [name for name in known if shutil.which(name)]
    if found:
        line("PASS", "Coding agent", "found on the command line: " + ", ".join(found))
    else:
        line("WARN", "Coding agent", "none found on the command line. If yours lives in your editor, that is fine.")


def check_port(env: dict) -> None:
    port = int(env.get("APP_PORT") or 8080)
    with socket.socket() as sock:
        sock.settimeout(1)
        busy = sock.connect_ex(("127.0.0.1", port)) == 0
    if not busy:
        return line("PASS", "Port", f"{port} is free")
    try:
        with urllib.request.urlopen(f"http://localhost:{port}/ping", timeout=3) as response:
            if json.load(response).get("status") == "Healthy":
                return line("PASS", "Port", f"{port} is the credit desk, already running")
    except (OSError, ValueError):
        pass
    line("FAIL", "Port", f"{port} is used by another program. Set APP_PORT=8090 in .env, or stop that program.")


def check_fakes_port(env: dict) -> None:
    port = int(env.get("FAKES_PORT") or 8099)
    with socket.socket() as sock:
        sock.settimeout(1)
        busy = sock.connect_ex(("127.0.0.1", port)) == 0
    if not busy:
        return line("PASS", "Fakes port", f"{port} is free")
    try:
        with urllib.request.urlopen(f"http://localhost:{port}/state", timeout=3) as response:
            if "slack" in json.load(response):
                return line("PASS", "Fakes port", f"{port} is the fakes, already running")
    except (OSError, ValueError):
        pass
    line("FAIL", "Fakes port", f"{port} is used by another program. Set FAKES_PORT=8098 in .env, or stop that program.")


def check_signin_port(env: dict) -> None:
    port = int(env.get("SIGNIN_PORT") or 8098)
    with socket.socket() as sock:
        sock.settimeout(1)
        busy = sock.connect_ex(("127.0.0.1", port)) == 0
    if not busy:
        return line("PASS", "Sign-in port", f"{port} is free")
    try:
        with urllib.request.urlopen(f"http://localhost:{port}/keys", timeout=3) as response:
            if "credit-desk-signin" in response.read().decode():
                return line("PASS", "Sign-in port", f"{port} is the sign-in service, already running")
    except (OSError, urllib.error.URLError):
        pass
    line("FAIL", "Sign-in port", f"{port} is used by another program. Set SIGNIN_PORT=8096 in .env, or stop that program.")


def check_slack(env: dict) -> None:
    """Says whether the settings are there. It never prints them, and it does not call Slack."""
    token, channel = env.get("SLACK_BOT_TOKEN", ""), env.get("SLACK_CHANNEL_ID", "")
    if not token and not channel:
        return line("WARN", "Slack", "no token and no channel in .env yet: you need both for the step with the real Slack")
    good = token.startswith("xoxb-") and channel.startswith(("C", "G"))
    line("PASS" if good else "FAIL", "Slack", "a token and a channel are set" if good else
         "the token should start with xoxb- and the channel id with C. A channel's name is not its id")


def check_spend(env: dict) -> None:
    """Thursday: what this laptop has spent today, from the desk's own table of model calls."""
    code, out = run("docker", "compose", "--project-directory", str(HERE), "exec", "-T", "db", "psql", "-U", "desk", "-d", "desk", "-tAc",
                    "select coalesce(sum(cost_usd), 0) from llm_calls where at >= date_trunc('day', now())")
    try:
        spent, limit = float(out.splitlines()[-1]), float(env.get("DAILY_LIMIT_USD") or 0.5)
    except (ValueError, IndexError):
        return  # the desk is not running yet, so there is nothing to read
    line("WARN" if spent >= limit * 0.8 else "PASS", "Spent today", f"${spent:.2f} of the ${limit:.2f} in DAILY_LIMIT_USD"
         + (". At the limit every model call stops: tell your instructor before you raise it." if spent >= limit * 0.8 else ""))


def check_machine() -> None:
    free_gb = shutil.disk_usage(HERE).free / 1e9
    chip = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "amd64", "AMD64": "amd64"}.get(platform.machine(), platform.machine())
    status = "PASS" if free_gb >= 3 else "WARN"
    line(status, "Disk and chip", f"{free_gb:.0f} GB free, {platform.system()} on {chip}")


if __name__ == "__main__":
    env = env_file()
    check_docker()
    check_python()
    check_key(env)
    check_free(env)
    check_agent()
    check_port(env)
    check_fakes_port(env)
    check_signin_port(env)
    check_slack(env)
    check_machine()
    check_spend(env)
    print("\nSomething needs fixing: read the FAIL lines above." if failed else "\nReady. Next: docker compose up --build")
    sys.exit(1 if failed else 0)
