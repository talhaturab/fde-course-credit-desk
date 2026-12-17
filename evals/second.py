"""Is the second model good enough to take over? Scored before anybody relies on it.

    docker compose exec app python -m evals.second               10 folders, the second model from the third call on
    docker compose exec app python -m evals.second --all         the 20 applications and the 8 harder folders
    docker compose exec app python -m evals.second --from-call 1 the second model alone

A fallback happens in the middle of a run: the second model has to read notes that another model wrote, and go on. So that is
what is scored. Right means what it means in evals.repeat: the drafts are exactly the labelled ones. Nothing is sent.

The rule, fixed before the first run: it may take over when at most 1 folder in 28 is wrong.
"""
import argparse
import asyncio
import json
import time

from evals import harness
from given import db, llm

TEN = ["APP-0001", "APP-0003", "APP-0004", "APP-0009", "APP-0011", "APP-0018", "APP-0020", "HARD-0002", "HARD-0004", "HARD-0008"]


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--from-call", type=int, default=3)
    parser.add_argument("--at-once", type=int, default=4)
    parser.add_argument("--save", default="")
    args = parser.parse_args()
    db.init()
    harness.own_memory("second")
    labels, seat, rows, started = harness.labels(), asyncio.Semaphore(args.at_once), [], time.perf_counter()

    async def one(folder: str) -> None:
        n = 0

        async def ask(**kw):
            nonlocal n
            n += 1
            return await llm.ask(**kw, **({"model": llm.SECOND, "providers": llm.SECOND_PROVIDERS} if n >= args.from_call else {}))
        async with seat:
            row = await harness.one_run("second", "agent", folder, labels[folder], ask=ask)
        rows.append(row)
        print(f"  {folder} {'right' if row['right'] else 'WRONG'}  {row['calls']} model calls{'  ' + '; '.join(row['why']) if row['why'] else ''}", flush=True)
    await asyncio.gather(*(one(f) for f in args.only or (list(labels) if args.all else TEN)))
    total = lambda key: sum(r[key] for r in rows)
    print(f"\nSECOND model={llm.SECOND} from_call={args.from_call} right={total('right')}/{len(rows)} needed={total('needed')}/{total('n_needed')} "
          f"cost=${total('cost'):.4f} per_run=${total('cost') / len(rows):.4f} wall_s={time.perf_counter() - started:.0f}")
    if args.save:
        (db.ROOT / "runs" / f"second-{args.save}.json").write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
