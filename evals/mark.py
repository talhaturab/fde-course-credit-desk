"""You mark the reasons in 12 credit memos, before you see what a model says about them.

    docker compose exec app python -m evals.mark sam

Read data/judge_rubric.md first. Each folder comes once, with two memos about it: its documents, what the desk's
tools returned, then the two memos. For each memo you answer the rubric's two questions, y or n, and say in a few
words what is wrong. Your marks are saved after every memo in evals/marks/<name>.json, so you can stop with Ctrl-C
and carry on later with the same command. Only when all 12 are saved does it open the key and show you the edits.

Open the folder beside it on the desk (http://localhost:8080/desk), or answer d to print the documents here.
"""
import json
import random
import sys

from evals import memos
from given import db


def yes(question: str, show) -> bool:
    while True:
        answer = input(f"  {question} (y/n, d: show the documents) ").strip().lower()
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False
        if answer == "d":
            show()


def show_documents(folder: str) -> None:
    for doc in db.documents(folder):
        print(f"\n--- {doc.name} ---\n{doc.text.strip()}")
    print()


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    db.init()
    name = sys.argv[1]
    mine = memos.people().get(name, {})
    memos.save_marks(name, mine)  # a name that cannot be a file name is refused before you start
    items = memos.memos()
    folders = sorted({m["application_id"] for m in items})
    random.Random(name).shuffle(folders)  # everybody has an order of their own, and the same one after a pause
    print(f"{len(items)} memos about {len(folders)} folders. Marked so far: {len(mine)}. The questions are in data/judge_rubric.md.")
    for n, folder in enumerate(folders, 1):
        left = [m for m in items if m["application_id"] == folder and m["id"] not in mine]
        if not left:
            continue
        print(f"\n{'=' * 100}\nFolder {n} of {len(folders)}: {folder}. Read it on the desk, or answer d to read it here.")
        for r in left[0]["tool_results"]:
            print(f"  {r['tool']}({', '.join(str(v) for v in r['args'].values())}) -> {json.dumps(r['result'], ensure_ascii=False)}")
        random.Random(name + folder).shuffle(left)
        for memo in left:
            print(f"\nMemo {memo['id']}. Recommendation: {memo['recommendation']} {', '.join(memo['policy_reasons'])}\n\n  {memo['rationale']}\n")
            show = lambda: show_documents(folder)  # noqa: E731
            mark = {"supported": yes("Is every statement true of the documents and the tool results?", show),
                    "complete": yes("Does it say what drives the recommendation, and what a signer would want to know?", show)}
            mark["fault"] = "" if memos.passed(mark) else input("  What is wrong, in a few words? ").strip()
            mine[memo["id"]] = mark
            memos.save_marks(name, mine)
    print(f"\nAll {len(items)} are marked and saved in evals/marks/{name}.json. Now the key:\n")
    key = memos.key()
    for memo in items:
        planted, mark = key[memo["id"]], mine[memo["id"]]
        truth = f"changed, {planted['planted']}: {planted['what']}" if planted["planted"] else "as the agent wrote it"
        print(f"  {memo['id']} {memo['application_id']}  you: {'pass' if memos.passed(mark) else 'fail'}   {truth}")
        if mark["fault"]:
            print(f"       you said: {mark['fault']}")
    print("\n\"As the agent wrote it\" does not mean without a fault. If you failed one of those, you may be right: see what your "
          "classmates said.\nNext, when you have written app/judge.py:  python -m evals.agree --judge")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nStopped. Your marks so far are saved; the same command carries on.")
