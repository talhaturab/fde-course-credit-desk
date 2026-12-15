"""The sandbox's half of code execution. It runs in its own container (see the
`sandbox` service in compose.yaml), which has no network, no key and no project files.

It watches one folder, /jobs/in. For each job file it finds, it runs the code as a
different, unprivileged user, with a time limit and a memory limit, and writes what
the code printed to /jobs/out. That folder pair is the only thing the sandbox shares
with the app, and the code being run cannot write to it: only this runner can.

Standard library only. Nothing here trusts the code it runs.
"""
import json
import os
import re
import resource
import shutil
import signal
import subprocess
import sys
import time

JOBS_IN, JOBS_OUT, SCRATCH = "/jobs/in", "/jobs/out", "/scratch"
RUN_AS = 23456                 # a user id that owns nothing and belongs to no group
SECONDS = 5                    # wall-clock limit for one job
MEMORY_BYTES = 512 * 2**20     # address space of one process; the container itself is capped at 256 MB
FILE_BYTES = 2**20             # the largest file the code may write
OUTPUT_CHARS = 10_000          # what goes back to the app, for stdout and for stderr
JOB_BYTES = 256 * 1024         # the largest job file the runner will read
JOB_NAME = re.compile(r"^[0-9a-f]{32}\.json$")


def _limits() -> None:
    """Runs in the child, after it has become RUN_AS and before the code starts."""
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
    resource.setrlimit(resource.RLIMIT_CPU, (SECONDS + 1, SECONDS + 1))
    resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_BYTES, FILE_BYTES))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)  # a file that grows too big gets an error, not a silent kill


def _as_sandbox_user(home: str, **extra) -> dict:
    return dict(user=RUN_AS, group=RUN_AS, extra_groups=[], start_new_session=True,
                stdin=subprocess.DEVNULL, env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": home,
                                               "PYTHONDONTWRITEBYTECODE": "1"}, **extra)


def _kill_everything_of_the_sandbox_user() -> None:
    """Ends every process of the job at once, whatever it started and wherever it moved it.

    In this container there are only three kinds of process: Docker's init (pid 1), this
    runner, and the job's. kill(-1) signals every process except pid 1 and the caller, in
    one step, so a job that keeps starting children cannot outrun it."""
    for _ in range(40):
        try:
            os.kill(-1, signal.SIGKILL)
        except ProcessLookupError:  # nothing left to signal
            pass
        if not _sandbox_user_processes():
            return
        time.sleep(0.05)  # killed processes are still being collected by init
    raise SystemExit("a job's processes could not be stopped; restarting")


def _sandbox_user_processes() -> int:
    n = 0
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                with open(f"/proc/{pid}/stat") as f:
                    state = f.read().rsplit(")", 1)[1].split()[0]
                if os.stat(f"/proc/{pid}").st_uid == RUN_AS and state != "Z":  # a zombie runs nothing
                    n += 1
            except (OSError, IndexError):
                pass
    return n


DIRTY = False  # set when something of a job could not be removed; the runner then restarts


def run(code: str, job: str) -> dict:
    work = os.path.join(SCRATCH, job)
    out = err = None
    timed_out = False
    try:
        os.mkdir(work)
        os.chmod(work, 0o777)  # the sandbox user works here and nowhere else: /scratch itself is the runner's
        with open(os.path.join(work, "main.py"), "w", encoding="utf-8", errors="replace") as f:
            f.write(code)
        # The output files are opened here and read back through the same handles, so the
        # code cannot swap them for a link to some other file.
        out = open(os.path.join(work, ".stdout"), "w+b")
        err = open(os.path.join(work, ".stderr"), "w+b")
        child = subprocess.Popen([sys.executable, "-I", "-u", "main.py"], cwd=work, stdout=out, stderr=err,
                                 preexec_fn=_limits, **_as_sandbox_user(work))
        try:
            exit_code = child.wait(timeout=SECONDS)
        except subprocess.TimeoutExpired:
            timed_out, exit_code = True, -9
        _kill_everything_of_the_sandbox_user()
        child.wait()
        result = {"exit_code": exit_code, "timed_out": timed_out}
        for name, handle in (("stdout", out), ("stderr", err)):
            handle.seek(0)
            text = handle.read(OUTPUT_CHARS * 4 + 1).decode("utf-8", errors="replace")
            result[name] = text[:OUTPUT_CHARS]
            result["truncated"] = result.get("truncated", False) or len(text) > OUTPUT_CHARS
        return result
    finally:
        for handle in (out, err):
            if handle:
                handle.close()
        _clean(work)


SWEEP = r"""
import os, shutil, sys
def again(fn, path, exc):
    # a folder the job made unreadable: its owner may open it up again, and so may this sweep
    try:
        os.chmod(os.path.dirname(path), 0o700); os.chmod(path, 0o700); fn(path)
    except OSError:
        pass
for top in sys.argv[1:]:
    for name in os.listdir(top):
        path = os.path.join(top, name)
        try:
            if os.path.isdir(path) and not os.path.islink(path):
                os.chmod(path, 0o700)
                shutil.rmtree(path, onexc=again)
            else:
                os.unlink(path)
        except (OSError, RecursionError):
            pass
"""


def _left_behind() -> bool:
    """True when a finished job still has something that a later job could find."""
    for folder in ("/dev/shm", "/dev/mqueue"):
        try:
            if os.listdir(folder):
                return True
        except OSError:
            pass
    for table in ("shm", "sem", "msg"):  # shared memory, semaphores and queues outlive their process
        try:
            with open(f"/proc/sysvipc/{table}") as f:
                if len(f.readlines()) > 1:
                    return True
        except OSError:
            pass
    return False


def _clean(work: str) -> None:
    """Empties the job's folder and /dev/shm. Files the code made belong to the sandbox
    user, so they are removed as that user; then the runner removes its own folder.
    If anything is left, DIRTY is set: the runner answers this job and then restarts,
    and the scratch space, which lives in memory, starts empty again."""
    global DIRTY
    try:
        subprocess.run([sys.executable, "-I", "-c", SWEEP, work, "/dev/shm"], timeout=10, cwd="/",
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **_as_sandbox_user("/"))
    except (subprocess.TimeoutExpired, OSError):
        pass
    _kill_everything_of_the_sandbox_user()
    try:
        shutil.rmtree(work, ignore_errors=True)
    except RecursionError:
        pass
    if os.path.exists(work) or _left_behind():
        DIRTY = True


SECRET_NAME = re.compile(r"API_KEY|OPENROUTER|TOKEN|SECRET|PASSWORD|DATABASE_URL", re.I)  # the image itself sets GPG_KEY, which is public


def main() -> None:
    given = sorted(n for n in os.environ if SECRET_NAME.search(n))
    if given:
        # The service was changed to hand this container the app's environment. Refuse to run any code.
        print(f"The sandbox was given {', '.join(given)}. Remove env_file and environment from the sandbox "
              "service in compose.yaml.", flush=True)
        time.sleep(30)
        raise SystemExit(1)
    for folder in (JOBS_IN, JOBS_OUT):
        os.makedirs(folder, mode=0o700, exist_ok=True)
        os.chmod(folder, 0o700)  # the runner and the app are root in their own containers; the sandbox user is not
    for name in os.listdir(SCRATCH):
        shutil.rmtree(os.path.join(SCRATCH, name), ignore_errors=True)
    for name in os.listdir(JOBS_OUT):  # results nobody collected
        path = os.path.join(JOBS_OUT, name)
        try:
            if time.time() - os.stat(path).st_mtime > 60:
                os.unlink(path)
        except OSError:
            pass
    print("sandbox runner ready", flush=True)
    last_beat = 0.0
    while True:
        if time.time() - last_beat > 1:  # the app reads this file's age to know the sandbox is alive
            with open("/jobs/alive", "w") as f:
                f.write(str(time.time()))
            last_beat = time.time()
        names = sorted(n for n in os.listdir(JOBS_IN) if JOB_NAME.match(n))
        if not names:
            time.sleep(0.05)
            continue
        name = names[0]
        path = os.path.join(JOBS_IN, name)
        fatal = None
        try:
            with open(path, "rb") as f:
                raw = f.read(JOB_BYTES + 1)
            os.unlink(path)  # taken before it is run: a job that breaks the runner is never run twice
            job = json.loads(raw)
            code = job["code"]
            if not isinstance(code, str):
                raise ValueError("code is not text")
            result = run(code, name[:-5])
        except FileNotFoundError:
            continue  # the app gave up on this job and removed it
        except BaseException as err:  # the job is answered whatever happened, and then the runner decides
            result = {"exit_code": -1, "timed_out": False, "stdout": "", "truncated": False,
                      "stderr": f"The sandbox could not run this job: {type(err).__name__}: {err}"[:500]}
            if not isinstance(err, (ValueError, KeyError, TypeError, OSError)):
                fatal = err
        tmp = os.path.join(JOBS_OUT, name + ".tmp")
        with open(tmp, "w") as f:
            json.dump(result, f)
        os.rename(tmp, os.path.join(JOBS_OUT, name))  # the app never sees a half-written result
        if fatal is not None or DIRTY:
            raise SystemExit(f"restarting after job {name[:-5]}: {fatal or 'something was left behind'}")


if __name__ == "__main__":
    main()
