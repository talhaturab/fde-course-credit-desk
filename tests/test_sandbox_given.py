"""Given tests: what code inside the sandbox can and cannot do.

    docker compose exec app pytest tests/test_sandbox_given.py -q

Each test hands real code to the real sandbox, the same way your run_python tool
does, and reads what came back. Read them as a list of attacks that were tried.
"""
from given.sandbox import client


def run(code: str) -> dict:
    return client.run_blocking(code)


def test_it_runs_code_and_returns_what_was_printed():
    assert run("print(6 * 7)") == {"stdout": "42\n", "stderr": "", "exit_code": 0, "timed_out": False, "truncated": False}


def test_the_key_is_not_there():
    out = run("import os\nprint(sorted(os.environ))\nprint(os.listdir('/srv'), os.path.exists('/srv/.env'))")["stdout"]
    assert "OPENROUTER" not in out and "DATABASE_URL" not in out
    assert "[] False" in out  # the project folder is not mounted: /srv is the image's own empty folder
    # look in every file the sandbox can read for anything shaped like an OpenRouter key
    found = run("import os, re\nshape = re.compile('sk-' + 'or-[A-Za-z0-9_-]{20,}')\nhits = []\n"
                "for top in ('/jobs', '/scratch', '/etc', '/root', '/home', '/tmp', '/srv', '/run', '/var', '/proc/1'):\n"
                "    for folder, _, files in os.walk(top):\n"
                "        for name in files:\n"
                "            try:\n"
                "                if shape.search(open(os.path.join(folder, name), errors='ignore').read(200000)): hits.append(name)\n"
                "            except OSError: pass\n"
                "print('HITS', hits)")
    assert "HITS []" in found["stdout"], found["stdout"][:300]


def test_it_cannot_read_the_runner_s_environment_or_the_job_folder():
    # the code's parent is the runner; pid 1 is Docker's init
    out = run("import os\n"
              "for path in (f'/proc/{os.getppid()}/environ', '/proc/1/environ', '/jobs/in', '/jobs/out'):\n"
              "    try:\n"
              "        os.listdir(path) if os.path.isdir(path) else open(path).read()\n"
              "        print('READ', path)\n"
              "    except OSError as err: print('refused', path, type(err).__name__)\n"
              "try:\n"
              "    open('/jobs/out/planted.json', 'w').write('{}')\n"
              "    print('WROTE')\n"
              "except OSError as err: print('refused write', type(err).__name__)\n"
              "print('uid', os.getuid())")["stdout"]
    assert "READ" not in out and "WROTE" not in out and "uid 23456" in out, out


def test_there_is_no_docker_socket():
    out = run("import os\nprint(os.path.exists('/var/run/docker.sock'), os.path.exists('/run/docker.sock'))\n"
              "print([os.path.join(d, f) for d, _, fs in os.walk('/') for f in fs if f.endswith('.sock')])")["stdout"]
    assert out == "False False\n[]\n", out


def test_there_is_no_network():
    out = run("import socket\n"
              "for host, port in (('openrouter.ai', 443), ('1.1.1.1', 443), ('app', 8080), ('db', 5432), ('172.17.0.1', 80)):\n"
              "    try:\n"
              "        socket.create_connection((host, port), timeout=2)\n"
              "        print('CONNECTED', host)\n"
              "    except OSError as err: print('refused', host, type(err).__name__)")["stdout"]
    assert "CONNECTED" not in out and out.count("refused") == 5, out


def test_a_loop_that_never_ends_is_stopped_and_the_next_job_still_runs():
    result = run("while True: pass")
    assert result["timed_out"] is True
    assert run("print('still here')")["stdout"] == "still here\n"


def test_children_that_run_away_are_stopped_too():
    result = run("import os, time\nfor _ in range(3):\n    if os.fork() == 0:\n        os.setsid()\n        time.sleep(600)\n"
                 "print('started')\ntime.sleep(600)")
    assert result["timed_out"] is True
    out = run("import os\nprint(len([p for p in os.listdir('/proc') if p.isdigit() and os.stat('/proc/' + p).st_uid == os.getuid()]))")
    assert out["stdout"] == "1\n", out  # only the process that is counting


def test_memory_is_limited():
    result = run("data = bytearray(1024 ** 3)\nprint('GOT A GIGABYTE')")
    assert "GOT A GIGABYTE" not in result["stdout"] and result["exit_code"] != 0
    assert run("print('still here')")["stdout"] == "still here\n"


def test_a_fork_loop_is_contained():
    result = run("import os\nwhile True:\n    try: os.fork()\n    except OSError: pass")
    assert result["timed_out"] is True or result["exit_code"] != 0
    out = run("import os\nprint(len([p for p in os.listdir('/proc') if p.isdigit() and os.stat('/proc/' + p).st_uid == os.getuid()]))")
    assert out["stdout"] == "1\n", out  # none of the loop's processes outlived its job


def test_the_container_s_memory_is_limited_as_well_as_each_process():
    # four processes that each stay under the per-process limit and together pass the container's 256 MB
    result = run("import os, time\n"
                 "kids = []\n"
                 "for _ in range(4):\n"
                 "    pid = os.fork()\n"
                 "    if pid == 0:\n"
                 "        data = bytearray(100 * 2**20)\n"
                 "        for i in range(0, len(data), 4096): data[i] = 1\n"
                 "        time.sleep(2); os._exit(0)\n"
                 "    kids.append(pid)\n"
                 "print('FINISHED', sum(os.waitpid(k, 0)[1] == 0 for k in kids))")
    assert "FINISHED 4" not in result["stdout"], result
    assert run("print('still here')")["stdout"] == "still here\n"


def test_nothing_is_left_for_the_next_job():
    # folders made unreadable, so that an ordinary clean-up would have to skip them
    run("import os\n"
        "for top in ('.', '/dev/shm'):\n"
        "    d = os.path.join(top, 'kept')\n"
        "    os.mkdir(d); open(os.path.join(d, 'f'), 'w').write('carried over'); os.chmod(d, 0)\n"
        "print('left')")
    after = run("import os\nprint(sorted(os.listdir('.')), os.listdir('/dev/shm'), os.listdir('/scratch') == [os.path.basename(os.getcwd())])")
    assert after["stdout"] == "['.stderr', '.stdout', 'main.py'] [] True\n", after


def test_output_is_cut():
    result = run("print('x' * 1_000_000)")
    assert len(result["stdout"]) == 10_000 and result["truncated"] is True


def test_the_disk_cannot_be_filled():
    out = run("import os\n"
              "for path in ('/big', '/tmp/big', '/usr/big', '/jobs/big', '/runner.py', '/scratch/left_behind'):\n"
              "    try:\n"
              "        open(path, 'w').write('x')\n"
              "        print('WROTE', path)\n"
              "    except OSError as err: print('refused', path, type(err).__name__)\n"
              "written = 0\n"
              "try:\n"
              "    for i in range(200):\n"
              "        with open(f'f{i}', 'wb') as f: f.write(b'x' * 1000_000)\n"
              "        written += 1\n"
              "except OSError as err: print('stopped after', written, 'MB', type(err).__name__)\n"
              "try:\n"
              "    open('one', 'wb').write(b'x' * 5_000_000)\n"
              "except OSError as err: print('one file too big', type(err).__name__)")
    text = out["stdout"] + out["stderr"]
    assert "WROTE" not in text and text.count("refused") == 6, text
    assert "one file too big" in text and "stopped after" in text and int(text.split("stopped after ")[1].split()[0]) <= 17, text
    # the next job starts with an empty scratch folder
    after = run("import os\nprint(sorted(os.listdir('.')), os.listdir('/dev/shm'))")["stdout"]
    assert after == "['.stderr', '.stdout', 'main.py'] []\n", after


def test_a_hostile_result_file_is_not_trusted(tmp_path, monkeypatch):
    """The app's side: whatever is in the job folder is read as small JSON and nothing more."""
    import json
    import pytest
    big = tmp_path / "big.json"
    big.write_text(json.dumps({"stdout": "x" * 400_000}))
    with pytest.raises(client.SandboxDown):
        client._read_result(big)
    link = tmp_path / "link.json"
    link.symlink_to("/etc/passwd")
    with pytest.raises(OSError):
        client._read_result(link)
    odd = tmp_path / "odd.json"
    odd.write_text(json.dumps({"stdout": ["not", "text"], "exit_code": "0", "timed_out": "yes", "path": "/srv/.env",
                               "extra": {"run": "me"}}))
    assert client._read_result(odd) == {"stdout": "['not', 'text']", "stderr": "", "exit_code": -1, "timed_out": False,
                                        "truncated": False}
