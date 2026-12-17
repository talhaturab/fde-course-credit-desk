"""Your image the way a cloud runs it, on your laptop. Run it outside the container: python given/cloud/rehearse.py

It builds for linux/amd64 and starts the image alone: no folder of yours inside, no sandbox, no fakes, no desk services, and the
database in another container. It asks the routes each cloud asks, kills the container in the middle of a run, starts a second
one on the other cloud's port, and has it carry the run on. One model run, a fifth of a cent. It deletes what it made.
"""
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from given.cloud.common import ROOT, settings  # noqa: E402

N = "credit-desk-rehearsal"
env = {**os.environ, **{k: v for k, v in settings().items() if k in ("OPENROUTER_API_KEY", "MODEL_FALLBACK")}}


def docker(*args: str, check: bool = True) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, env=env, cwd=ROOT)
    if check and done.returncode:
        clean()
        sys.exit(f"docker {args[0]} failed: {done.stderr.strip()[-600:]}")
    return done.stdout.strip()


def clean() -> None:
    for name in (f"{N}-one", f"{N}-two", f"{N}-db"):
        docker("rm", "-f", name, check=False)
    docker("network", "rm", N, check=False)


def ask(port: int, path: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, str]:
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", json.dumps(body).encode() if body else None, {**({"Content-Type": "application/json"} if body else {}), **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=240) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode()[:300]
    except OSError:
        return 0, ""


def serve(name: str, inside: int, outside: int) -> None:
    # "-e NAME" without a value hands the value over without writing it on the command line
    docker("run", "-d", "--name", name, "--platform", "linux/amd64", "--network", N, "-p", f"127.0.0.1:{outside}:{inside}", "-e", f"APP_PORT={inside}", "-e", "MAX_STEPS=20",
           "-e", f"DATABASE_URL=postgresql://desk:desk@{N}-db:5432/desk", "-e", "OPENROUTER_API_KEY", "-e", "MODEL_FALLBACK", N)
    for _ in range(90):
        if ask(outside, "/ping")[0] == 200:
            return
        time.sleep(1)
    print(docker("logs", name)[-800:])
    clean()
    sys.exit(f"{name} did not answer.")


def sql(query: str) -> str:
    return docker("exec", f"{N}-db", "psql", "-U", "desk", "-d", "desk", "-tAc", query, check=False)


def main() -> None:
    clean()
    print("building for linux/amd64 (a few minutes the first time on an Apple-silicon Mac)")
    docker("buildx", "build", "--platform", "linux/amd64", "-t", N, "--load", ".")
    print("  the image is", docker("image", "inspect", N, "--format", "{{.Os}}/{{.Architecture}}"), "| .env inside:", docker("run", "--rm", "--platform", "linux/amd64", N, "sh", "-c", "test -e .env && echo YES || echo no"))
    docker("network", "create", N)
    docker("run", "-d", "--name", f"{N}-db", "--network", N, "-e", "POSTGRES_USER=desk", "-e", "POSTGRES_PASSWORD=desk", "-e", "POSTGRES_DB=desk", "postgres:17-alpine")
    time.sleep(5)
    print("first container, port 8080: what AgentCore Runtime asks")
    serve(f"{N}-one", 8080, 18080)
    ping, ready = ask(18080, "/ping"), ask(18080, "/readiness")
    desk = ask(18080, "/desk", headers={"Host": "agent.example.com"})[0]
    print(f"  GET /ping {ping[0]} {ping[1]}\n  the desk, asked under another name: {desk}")
    threading.Thread(target=ask, args=(18080, "/invocations", {"action": "assess", "application_id": "APP-0009"}), daemon=True).start()
    turn = 0
    for _ in range(240):
        turn = int(sql("select coalesce(max(turn), 0) from run_state") or 0)
        if turn >= 2:
            break
        time.sleep(0.5)
    docker("kill", f"{N}-one")
    run_id = sql("select run_id from run_state order by updated_at desc limit 1")
    print(f"  killed in the middle of run {run_id}, after turn {turn}. The run lies in the database outside")
    print("second container, port 8088: what Foundry asks")
    serve(f"{N}-two", 8088, 18088)
    ready = ask(18088, "/readiness")
    print(f"  GET /readiness {ready[0]} {ready[1]}")
    status, text = ask(18088, "/invocations", {"action": "assess", "application_id": "APP-0009", "run_id": run_id}, {"x-agent-session-id": "s-1", "x-agent-user-id": "u-1"})
    result = json.loads(text)["result"] if status == 200 else {}
    print(f"  POST /invocations {status} {json.dumps({k: result.get(k) for k in ('outcome', 'recommendation', 'stopped', 'error')}) if result else text}")
    drafts = sql("select count(*) from actions")
    docker("stop", "-t", "20", f"{N}-two")
    code = docker("inspect", f"{N}-two", "--format", "{{.State.ExitCode}}")
    clean()
    print(f"\nREHEARSAL ping={ping[0]} readiness={ready[0]} desk_elsewhere={desk} killed_after_turn={turn} carried_on_from={result.get('from_turn')} "
          f"recommendation={result.get('recommendation')} drafts={drafts} exit={code}")


if __name__ == "__main__":
    main()
