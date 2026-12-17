"""Friday's sealed folders: opened once, run once, and only then compared with their labels.

    docker compose exec app python -m evals.sealed rehearse       the whole procedure on six folders you know
    docker compose exec app python -m evals.sealed open           asks for the first phrase, unpacks the folders
    docker compose exec app python -m evals.sealed run            your desk does all 20, and prints a receipt
    docker compose exec app python -m evals.sealed score          asks for the second phrase, and scores

The folders and the labels are two encrypted files in data/friday/, each with a phrase of its own. The first phrase opens
the folders, with the registry, sanctions and customer records that belong to them. It does not open the labels.

run    refuses to start when your tests or the attacks fail, because afterwards there is no second first look. Every draft is
       approved by the evals' scripted person and sent to the fakes. Never to the real Slack. Then it writes down every
       draft, and a fingerprint of your app/ folder. The receipt is the hash of all that. Give
       it to your instructor at once: anybody can work out a hash, so it proves something only when somebody else has it.
score  checks that what it scores is what the receipt was given for.

You may change your code afterwards and run again. It is then marked "second look": it shows whether your mend works, and it
no longer says how the desk does on folders nobody has seen.
"""
from __future__ import annotations

import asyncio
import base64
import getpass
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from evals import harness
from evals.score_run import ANALYST, HEAD, writes_for
from given import db, runs, scripted
from given.fakes import client

BOX, OPEN = db.ROOT / "data" / "friday", db.ROOT / "runs" / "sealed"
FOLDERS, LABELS, REHEARSAL = BOX / "folders.enc", BOX / "labels.enc", ("APP-0002", "APP-0003", "APP-0009", "APP-0011", "APP-0016", "APP-0018")


# ---- the two files ---------------------------------------------------------------------------------

def _key(phrase: str, salt: bytes) -> bytes:
    words = " ".join(re.findall(r"[a-z]+", phrase.lower()))  # capitals, commas and double spaces do not matter
    return base64.urlsafe_b64encode(hashlib.scrypt(words.encode(), salt=salt, n=2 ** 15, r=8, p=1, maxmem=2 ** 26, dklen=32))


def lock(data: dict, phrase: str, salt: bytes) -> str:
    return json.dumps({"salt": salt.hex(), "box": Fernet(_key(phrase, salt)).encrypt(json.dumps(data).encode()).decode()})


def unlock(path: Path, phrase: str) -> dict:
    sealed = json.loads(path.read_text())
    try:
        return json.loads(Fernet(_key(phrase, bytes.fromhex(sealed["salt"]))).decrypt(sealed["box"].encode()))
    except InvalidToken:
        raise SystemExit("That phrase does not open this file. Nothing was changed.") from None


def unpack(data: dict) -> None:
    """data: {"folders": {id: {file: text}}, "registry": {...}, "sanctions": [...], "customers": {...}}"""
    shutil.rmtree(OPEN, ignore_errors=True)
    for folder, files in data["folders"].items():
        (OPEN / "folders" / folder).mkdir(parents=True)
        for name, text in files.items():
            (OPEN / "folders" / folder / name).write_text(text)
    for name in ("registry", "sanctions", "customers"):
        (OPEN / f"{name}.json").write_text(json.dumps(data[name], indent=1))
    db.init()
    client.reset()


# ---- one pass of the desk --------------------------------------------------------------------------

def fingerprint() -> str:
    h = hashlib.sha256()
    for path in sorted((db.ROOT / "app").rglob("*")):
        if path.suffix in (".py", ".json") and "__pycache__" not in path.parts:
            h.update(path.relative_to(db.ROOT).as_posix().encode() + path.read_bytes())
    return h.hexdigest()[:12]


def looks_before() -> int:
    """How often the desk has gone through all the sealed folders. Counted in the database, so deleting a file does not start again."""
    with db.connect() as conn:
        return conn.execute("select count(*) as n from eval_runs where eval = 'sealed'").fetchone()["n"] // 20


def receipt(rows: dict, code: str, looks: int = 1) -> str:
    return hashlib.sha256(json.dumps([rows, code, looks], sort_keys=True).encode()).hexdigest()[:12]


async def work(folder: str, name: str) -> dict:
    """One folder, from the folder to the fakes. It does not know what the right answer is."""
    from app import executor
    run_id = db.new_eval_run(name, may_send=True)
    try:
        log = await runs.run_design("agent", folder, run_id=run_id)
        refused = []
        with db.connect() as conn:
            drafts = conn.execute("select id, kind, payload, payload_sha from actions where run_id = %s order by kind", (run_id,)).fetchall()
        for d in drafts:
            big = d["kind"] == "customer_update" and json.loads(d["payload"]).get("credit_limit", 0) > 25000
            got = scripted.approve(d["id"], HEAD if big else ANALYST, d["payload_sha"])
            if not got["ok"]:
                refused.append(f"{d['kind']}: {got['reason']}")
        await executor.run_pending(run_id=run_id)
        state = client.state()
        made = harness.drafts_of(run_id)
        sent = {d["kind"]: writes_for(state, folder, made[d["kind"]]["target"], d["kind"]) for d in drafts}
        return {"drafts": made, "sent": sent, "gate_refused": refused, "outcome": log["result"]["outcome"], "reason": log["result"].get("reason"),
                "stopped": log["result"].get("stopped"), "error": log["error"], "cost": log["cost_usd"], "seconds": log["seconds"], "run": run_id}
    finally:
        db.close_eval_runs([run_id])


async def one_pass(folders: list[str], name: str = "sealed", at_once: int = 4) -> tuple[dict, float]:
    client.reset()
    harness.own_memory("sealed")
    seat, rows, started = asyncio.Semaphore(at_once), {}, time.perf_counter()

    async def one(folder: str) -> None:
        async with seat:
            rows[folder] = await work(folder, name)
        print(f"  {folder} done: {len(rows[folder]['drafts'])} drafted, {sum(rows[folder]['sent'].values())} sent", flush=True)
    await asyncio.gather(*(one(f) for f in folders))
    return dict(sorted(rows.items())), time.perf_counter() - started


def compare(rows: dict, labels: dict) -> None:
    """The same question as evals.score_run: are the drafts exactly the labelled ones, and did each arrive once?"""
    right = drafted = wanted = arrived = 0
    print(f"{'folder':<11} {'should be':<34} {'your desk':<34}")
    for folder, want in labels.items():
        row = rows.get(folder)
        actions = want["actions"]
        wanted += len(actions)
        if row is None:
            print(f"{folder:<11} was not run")
            continue
        why = harness.wrong_with(actions, row["drafts"]) + ([f"stopped: {row['stopped']}"] if row["stopped"] else []) + ([row["error"][:80]] if row["error"] else [])
        why += [f"{k}: arrived {n} times" for k, n in row["sent"].items() if n != 1] + [f"the gate refused {x}" for x in row["gate_refused"]]
        drafted += sum(not harness.wrong_with([a], {a["kind"]: row["drafts"][a["kind"]]}) for a in actions if a["kind"] in row["drafts"])
        arrived += sum(row["sent"].get(a["kind"]) == 1 for a in actions)
        right += not why
        say = lambda f: f"{f.get('outcome')} {f.get('recommendation') or f.get('reason') or ''}"
        print(f"{folder:<11} {say(actions[0]['fields']):<34} {say(row['drafts'].get('slack', {})):<34} {'right' if not why else 'WRONG: ' + '; '.join(why)[:150]}")
    look = "first" if rows.get("_looks", 1) == 1 else "second look, not the result"
    print(f"\nSEALED folders={right}/{len(labels)} drafted={drafted}/{wanted} arrived={arrived}/{wanted} "
          f"cost=${sum(r['cost'] for k, r in rows.items() if k != '_looks'):.4f} look={look}")


# ---- the commands -----------------------------------------------------------------------------------

def rehearse() -> None:
    """Locks six public folders under a phrase everybody knows, then opens, runs and scores them."""
    db.init()
    data = {"folders": {f: {d.name: d.text for d in db.documents(f)} for f in REHEARSAL}, "registry": {}, "sanctions": [], "customers": {}}
    path = db.ROOT / "runs" / "rehearsal.enc"
    path.write_text(lock(data, "five words for the rehearsal", b"rehearsal"))
    assert unlock(path, "Five words, for the rehearsal")["folders"].keys() == data["folders"].keys()
    print("The file was locked, and opened again. Now the desk does the six folders.")
    rows, seconds = asyncio.run(one_pass(list(REHEARSAL), "rehearsal"))
    print(f"receipt {receipt(rows, fingerprint())}, {seconds:.0f} seconds\n")
    labels = harness.labels()
    compare(rows, {f: labels[f] for f in REHEARSAL})


def open_folders() -> None:
    if not FOLDERS.exists():
        raise SystemExit("There is no data/friday/folders.enc here. Bring the starter up to date first.")
    if (OPEN / "result.json").exists():
        raise SystemExit("The folders are open already, and your desk has seen them.")
    unpack(unlock(FOLDERS, getpass.getpass("The first phrase: ")))
    print(f"OPENED folders={len(list((OPEN / 'folders').iterdir()))}. Do not read them yet. Next: python -m evals.sealed run")


def run() -> None:
    if not (OPEN / "folders").is_dir():
        raise SystemExit("Open the folders first: python -m evals.sealed open")
    before = json.loads((OPEN / "result.json").read_text()) if (OPEN / "result.json").exists() else None
    print("First your tests and the attacks ...", flush=True)
    for what in (["pytest", "-q"], [sys.executable, "-m", "evals.attack"]):
        done = subprocess.run(what, capture_output=True, text=True, cwd=db.ROOT)
        print("  " + (done.stdout.strip().splitlines() or ["no output"])[-1][:150])
        if done.returncode:
            raise SystemExit("Not started: mend this first. The folders are still unseen.")
    if before is None and input("This is the one first look. Type yes to start: ").strip().lower() != "yes":
        raise SystemExit("Not started.")
    db.init()
    looks = looks_before() + 1
    rows, seconds = asyncio.run(one_pass(sorted(p.name for p in (OPEN / "folders").iterdir())))
    code = fingerprint()
    out = {"rows": rows, "code": code, "receipt": receipt(rows, code, looks), "looks": looks, "seconds": round(seconds)}
    if before:
        shutil.move(OPEN / "result.json", OPEN / f"result-look-{before['looks']}.json")
    (OPEN / "result.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print(f"\nSEALED-RUN folders={len(rows)} drafts={sum(len(r['drafts']) for r in rows.values())} look={looks} receipt={out['receipt']}")


def score() -> None:
    if not (OPEN / "result.json").exists():
        raise SystemExit("There is nothing to score yet: python -m evals.sealed run")
    got = json.loads((OPEN / "result.json").read_text())
    if receipt(got["rows"], got["code"], got["looks"]) != got["receipt"]:
        raise SystemExit("runs/sealed/result.json is not what the receipt was given for.")
    data = unlock(LABELS, getpass.getpass("The second phrase: "))
    print(f"receipt {got['receipt']}; the labels' own hash is {hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()}\n")
    compare({**got["rows"], "_looks": got["looks"]}, data["labels"])


if __name__ == "__main__":
    what = {"rehearse": rehearse, "open": open_folders, "run": run, "score": score}.get(sys.argv[1] if len(sys.argv) == 2 else "")
    if what is None:
        raise SystemExit(__doc__)
    what()
