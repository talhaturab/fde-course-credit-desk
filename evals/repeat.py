"""The same folders, several times: is the answer the same, and is the way to it?

    docker compose exec app python -m evals.repeat                                  6 folders, 5 times each, 4 at once
    docker compose exec app python -m evals.repeat --only HARD-0003 --times 10
    docker compose exec app python -m evals.repeat --design team --times 1

It scores what each run DRAFTED against the labels. It approves nothing and sends nothing: two runs
of one folder would otherwise look like a duplicate, and the desk would fill with drafts a person
could approve by mistake. Each run's drafts are closed when it has been scored.

Counted, for each folder and in total (fixed before any run was measured):
  right       runs whose drafts are exactly the labelled ones (kind, target, fields) with nothing extra
  every time  folders right in every one of their runs
  needed      calls the policy requires, made without an error and with exactly the right arguments
  figures     runs of a folder that proceeds with all eight ratio figures right
  calls       model calls in a run
  paths       different orders of tool calls: 1 means every run took the same way
  refused     tool calls the policy refused
"""
import argparse
import asyncio
import json
import statistics
import time
from collections import Counter

from evals import harness
from given import db, runs

SIX = ["APP-0001", "APP-0009", "APP-0020", "HARD-0002", "HARD-0004", "HARD-0008"]


def span(values: list, form: str = "{}") -> str:
    low, high = form.format(min(values)), form.format(max(values))
    return low if low == high else f"{low} to {high}"


def report(rows: list[dict], design: str, folders: list[str], wall: float) -> None:
    by = {f: [r for r in rows if r["application"] == f] for f in folders}
    print(f"\n{'folder':<10} {'right':>6} {'model calls':>12} {'tool calls':>11} {'paths':>6} {'cost $':>18} {'seconds':>10}")
    for folder, mine in by.items():
        if mine:
            print(f"{folder:<10} {sum(r['right'] for r in mine)}/{len(mine):<4} {span([r['calls'] for r in mine]):>12} "
                  f"{span([len(r['path']) for r in mine]):>11} {len({tuple(r['path']) for r in mine}):>6} "
                  f"{span([r['cost'] for r in mine], '{:.4f}'):>18} {span([r['seconds'] for r in mine], '{:.0f}'):>10}")
    wrong = [(r["application"], r["run"], w) for r in rows for w in r["why"]]
    print("\nNot right:" if wrong else "\nEvery run was right.")
    for folder, run, why in wrong:
        print(f"  {folder} {run}: {why}")
    refused = Counter(x for r in rows for x in r["refused"])
    total = lambda key: sum(r[key] for r in rows)
    print(f"Refused by policy: {', '.join(f'{k}={v}' for k, v in sorted(refused.items())) or 'nothing'}")
    print(f"\nREPEAT design={design} right={total('right')}/{len(rows)} every_time={sum(bool(m) and all(r['right'] for r in m) for m in by.values())}/{len(by)} "
          f"needed={total('needed')}/{total('n_needed')} figures={total('figures')}/{total('n_figures')} "
          f"calls={total('calls') / len(rows):.1f} paths={len({(r['application'], tuple(r['path'])) for r in rows})} refused={sum(refused.values())} "
          f"cost=${total('cost'):.4f} per_run=${total('cost') / len(rows):.4f} median_s={statistics.median(r['seconds'] for r in rows):.0f} "
          f"worst_s={max(r['seconds'] for r in rows):.0f} wall_s={wall:.0f}")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--design", default="agent", choices=["agent", "team", "langgraph", "pydantic"])
    parser.add_argument("--only", nargs="*", help="application ids; default: six folders")
    parser.add_argument("--all", action="store_true", help="the 20 applications and the 8 harder folders")
    parser.add_argument("--times", type=int, default=5)
    parser.add_argument("--at-once", type=int, default=4, help="runs going on at the same time")
    parser.add_argument("--save", default="", help="a name: the rows are kept in runs/repeat-<name>.json")
    args = parser.parse_args()
    db.init()
    db.close_eval_runs()  # what an eval that was killed left behind
    labels = harness.labels()
    folders = args.only or (list(labels) if args.all else SIX)
    unknown = [f for f in folders if f not in labels]
    if unknown:
        raise SystemExit(f"No label for {', '.join(unknown)}. Known: {', '.join(labels)}")
    space = harness.own_memory("repeat")
    print(f"{len(folders)} folders, {args.times} times each, {args.at_once} at once. Memory space {space} (empty). Nothing is sent.")
    seat, rows, started = asyncio.Semaphore(args.at_once), [], time.perf_counter()

    async def one(folder: str) -> None:
        async with seat:
            row = await harness.one_run("repeat", args.design, folder, labels[folder])
        rows.append(row)
        print(f"  {folder} {'right' if row['right'] else 'WRONG'}  {row['calls']} model calls, {len(row['path'])} tool calls", flush=True)

    await asyncio.gather(*(one(f) for _ in range(args.times) for f in folders))
    report(rows, args.design, folders, time.perf_counter() - started)
    if args.save:
        (db.ROOT / "runs").mkdir(exist_ok=True)
        (db.ROOT / "runs" / f"repeat-{args.save}.json").write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except RuntimeError as err:
        raise SystemExit(f"Cannot score: {err}")
