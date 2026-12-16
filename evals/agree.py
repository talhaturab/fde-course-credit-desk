"""How far can the judge's marks be trusted? Compared with planted faults, with people, and with itself.

    docker compose exec app python -m evals.agree --judge        your judge marks the 12 memos, twice, then the report
    docker compose exec app python -m evals.agree                the report again, from the saved marks. No model call
    docker compose exec app python -m evals.agree --judge --model deepseek/deepseek-v4.1-flash-1017 --save flash-1017

People's marks are the files in evals/marks/. Copy a classmate's file in beside yours and it is counted.

Reported (fixed before the first judge run):
  faults found      memos the course changed, marked as failing, whatever the reason given
  the right half    of those found, the ones failed on the question the change was made to
  as written        memos nobody changed, marked as failing. Read each one: it may be a real fault the agent made
  same twice        memos given the same two answers in both passes
  agreement         memos on which two markers both say pass or both say fail. With k of n the report gives the
                    range the true rate plausibly lies in (95%, Wilson): with 12 memos it is wide
"""
import argparse
import asyncio
import itertools
import json
import math

from evals import memos
from given import db, llm

HOME = db.ROOT / "runs"


def span(k: int, n: int) -> str:
    """k of n, and the Wilson interval: what the true rate could plausibly be."""
    if not n:
        return "none"
    p, z = k / n, 1.96
    middle, half = (p + z * z / (2 * n)) / (1 + z * z / n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return f"{k} of {n} ({max(0, middle - half):.0%} to {min(1, middle + half):.0%})"


async def run_judge(items: list[dict], model: str, passes: int) -> list[dict]:
    try:
        from app import judge
    except ImportError as err:
        raise SystemExit(f"app/judge.py is not ready yet ({err}). You write it in the step \"A judge for the reasons\".")
    seats, out = asyncio.Semaphore(6), []

    async def one(memo: dict, n: int) -> None:
        async with seats:
            try:
                mark = await judge.judge(memo, model=model)
            except llm.OverDailyLimit:
                raise
            except llm.LLMError as err:  # no usable reply: said, and counted as no mark
                print(f"  no mark for {memo['id']}, pass {n}: {str(err)[:120]}")
                return
            out.append({"id": memo["id"], "pass": n, **mark})
    await asyncio.gather(*(one(m, n) for n in range(1, passes + 1) for m in items))
    return sorted(out, key=lambda m: (m["id"], m["pass"]))


def report_judge(name: str, items: list[dict], rows: list[dict]) -> dict:
    """The judge against the planted faults and against itself. Returns its first pass, as a marker like any other."""
    key, ids = memos.key(), [m["id"] for m in items]
    first = {r["id"]: r for r in rows if r["pass"] == 1}
    print(f"\nThe judge, {name}: {len(rows)} marks, ${sum(r['cost_usd'] for r in rows):.4f}, "
          f"answered by {', '.join(sorted({r['answered_by'] for r in rows}))}")
    for n in sorted({r["pass"] for r in rows}):
        marks = {r["id"]: r for r in rows if r["pass"] == n}
        changed = [i for i in ids if i in marks and key[i]["planted"]]
        caught = [i for i in changed if not memos.passed(marks[i])]
        half = [i for i in caught if not marks[i][key[i]["planted"]]]
        written = [i for i in ids if i in marks and not key[i]["planted"]]
        print(f"  pass {n}: faults found {span(len(caught), len(changed))}; on the right question {len(half)}; "
              f"as written, marked as failing {span(sum(not memos.passed(marks[i]) for i in written), len(written))}")
    both = [[r for r in rows if r["id"] == i] for i in ids]
    both = [b for b in both if len(b) > 1]
    print(f"  same twice: {span(sum(len({(r['supported'], r['complete']) for r in b}) == 1 for b in both), len(both))}")
    print("\n  Every memo it failed, in its own words. Check each one in the folder:")
    for r in rows:
        if not memos.passed(r):
            planted = key[r["id"]]
            print(f"    {r['id']} pass {r['pass']} [{'changed, ' + planted['planted'] if planted['planted'] else 'as written'}] {r['fault'][:230]}")
    missed = sorted({r["id"] for r in rows if key[r["id"]]["planted"] and memos.passed(r)})
    for i in missed:
        print(f"    MISSED {i}: {key[i]['what']}")
    return first


def report_people(items: list[dict], people: dict[str, dict], judges: dict[str, dict]) -> None:
    key, ids = memos.key(), [m["id"] for m in items]
    print("\nPeople, against the planted faults:")
    for name, marks in people.items():
        changed = [i for i in ids if i in marks and key[i]["planted"]]
        written = [i for i in ids if i in marks and not key[i]["planted"]]
        print(f"  {name:<14} faults found {span(sum(not memos.passed(marks[i]) for i in changed), len(changed))}; as written, "
              f"marked as failing {sum(not memos.passed(marks[i]) for i in written)} of {len(written)}")
    groups = {**people}
    if len(people) > 2:  # a majority needs at least three
        groups["the majority"] = {}
        for i in ids:
            votes = [memos.passed(m[i]) for m in people.values() if i in m]
            if votes and sum(votes) * 2 != len(votes):
                groups["the majority"][i] = {"supported": sum(votes) * 2 > len(votes), "complete": True}
    same = lambda a, b: [memos.passed(a[i]) == memos.passed(b[i]) for i in ids if i in a and i in b]  # noqa: E731
    print("\nAgreement, pass or fail:")
    for a, b in itertools.combinations(people, 2):
        hits = same(people[a], people[b])
        print(f"  {a} and {b}: {span(sum(hits), len(hits))}")
    for judge_name, marks in judges.items():
        for name in groups:
            hits = same(groups[name], marks)
            print(f"  {name} and the judge ({judge_name}): {span(sum(hits), len(hits))}")
    if len(people) < 2:
        print("  (only one person's marks here: copy a classmate's file into evals/marks/ to see how far people agree)")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--judge", action="store_true", help="run app/judge.py now (model calls)")
    parser.add_argument("--model", default=llm.JUDGE)
    parser.add_argument("--save", default="", help="a short name for this judge; default: the model's")
    parser.add_argument("--passes", type=int, default=2)
    parser.add_argument("--all", action="store_true", help="all 24 memos, not the 12 for class")
    parser.add_argument("--without-marks", action="store_true", help="show the key although nobody here has marked")
    args = parser.parse_args()
    db.init()
    items, people = memos.memos(only_class=not args.all), memos.people()
    people = {n: m for n, m in people.items() if all(i["id"] in m for i in memos.memos())}  # finished markers only
    if not people and not args.without_marks:
        raise SystemExit("Nobody has finished marking yet: the report shows the key. First: python -m evals.mark <your name>")
    HOME.mkdir(exist_ok=True)
    if args.judge:
        name = args.save or args.model.split("/")[-1]
        rows = await run_judge(items, args.model, args.passes)
        (HOME / f"judge-{name}.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False))
    judges, ids = {}, {m["id"] for m in items}
    for path in sorted(HOME.glob("judge-*.json")):
        rows = [r for r in json.loads(path.read_text()) if r["id"] in ids]
        if rows:
            judges[path.stem.removeprefix("judge-")] = report_judge(path.stem.removeprefix("judge-"), items, rows)
    if people:
        report_people(items, people, judges)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except llm.LLMError as err:
        raise SystemExit(f"Stopped: {err}")
