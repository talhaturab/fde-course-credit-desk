"""Named points where a test may stop the process, to prove that a run survives a kill.

Your code calls crash.point("after_send") at each place a process could die. Nothing
happens unless the environment variable CRASH_AT names that point:

    CRASH_AT=pause:after_send   print a line saying where it is, then wait to be killed from outside
    CRASH_AT=exit:after_send    end the process at once, as a power cut would (no clean-up runs)
    CRASH_AT=sleep:after_claim:2   wait 2 seconds there, then go on (to make two processes overlap)

evals/kill_test.py uses pause: it starts your code, waits for the line, and sends SIGKILL.
"""
import os
import sys
import time

from given import runs


def point(name: str) -> None:
    wanted = os.environ.get("CRASH_AT", "")
    if not wanted:
        return
    how, _, rest = wanted.partition(":")
    where, _, seconds = rest.partition(":")
    if where != name:
        return
    if how == "sleep":
        time.sleep(float(seconds or 1))
        return
    print(f"CRASH-POINT {name} run={runs.current_id()} pid={os.getpid()}", flush=True)
    if how == "exit":
        os._exit(9)
    if how == "pause":
        sys.stdout.flush()
        while True:  # the test kills the process from outside
            time.sleep(60)
