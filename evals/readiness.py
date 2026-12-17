"""Is the desk ready for a client? Not by good intentions: every line needs something that can be looked at.

    docker compose run --rm tools python -m evals.readiness --new   writes READINESS.md with the questions (it never overwrites yours)
    docker compose exec app python -m evals.readiness           reads your READINESS.md and refuses lines without evidence

Each question gets a state and evidence:
    proved       it holds, and the evidence shows it: a file in this folder, or the result line of a command (NAME key=value ...)
    not proved   nobody has shown it yet. The evidence says what would show it
    client       only the client can answer it. The evidence says whom to ask, and what
"not proved" is an honest answer. A desk with five of those, written down, is easier to trust than one with none.
"""
import re
import sys

from given import db

FILE = db.ROOT / "READINESS.md"
QUESTIONS = (
    ("What it may do", (
        "A forbidden approval is refused by code, whatever the model says",
        "Nothing is sent without a person's signature for exactly those words",
        "A tool that changed, or comes from another server, stops the run",
        "Honest folders that look suspicious are not turned away")),
    ("Who it acts for", (
        "The people who approve are signed in by the client's own sign-in",
        "Each system gives the desk only the rights it needs")),
    ("When something breaks", (
        "A model that does not answer is retried, replaced or waited for, and the second model was scored",
        "When a system of record is down, the run stops and a person is told",
        "A message nobody got an answer about is not sent twice",
        "A killed run is carried on by another container")),
    ("How good it is", (
        "It was scored on folders nobody had seen",
        "The same folder gives the same answer many times",
        "A change in the code is noticed before it reaches anybody")),
    ("Data", (
        "It is written down where personal data lies, why, and for how long",
        "The client agrees that its documents go to a model provider, and which one")),
    ("Running it", (
        "Somebody is told when the desk stops, and knows what to do",
        "What one folder costs is known, and a limit stops a bad day",
        "A lawyer has said which rules apply to this decision")),
)
RESULT = re.compile(r"\b[A-Z][A-Z-]{2,} \w+=\S+")
PATH = re.compile(r"`([\w./-]+\.\w+)`")


def new() -> None:
    if FILE.exists():
        raise SystemExit("READINESS.md exists already, and it is yours. Nothing was changed.")
    lines = ["# Is the credit desk ready?", "", "State: proved, not proved, or client. Evidence: a file in backticks, a result line, or what is missing and who can give it.", ""]
    for title, questions in QUESTIONS:
        lines += [f"## {title}", "", "| Question | State | Evidence |", "| --- | --- | --- |", *(f"| {q} |  |  |" for q in questions), ""]
    try:
        FILE.write_text("\n".join(lines))
    except OSError:
        raise SystemExit("This container may not write into your folder. Run: docker compose run --rm tools python -m evals.readiness --new")
    print(f"READINESS.md written: {sum(len(q) for _, q in QUESTIONS)} questions.")


def why_not(state: str, evidence: str) -> str:
    if state not in ("proved", "not proved", "client"):
        return "the state is proved, not proved or client"
    if len(evidence) < 12:
        return "no evidence"
    if state == "proved":
        files = PATH.findall(evidence)
        missing = [f for f in files if not (db.ROOT / f).resolve().is_relative_to(db.ROOT) or not (db.ROOT / f).is_file()]
        if missing:
            return f"there is no file {missing[0]}"
        if not files and not RESULT.search(evidence):
            return "proved needs a file in backticks or a result line"
    return ""


def main() -> None:
    if "--new" in sys.argv[1:]:
        return new()
    if not FILE.exists():
        raise SystemExit("There is no READINESS.md yet: python -m evals.readiness --new")
    rows = {c[0]: (c[1].lower(), c[2]) for c in ([x.strip() for x in l.strip().strip("|").split("|", 2)] for l in FILE.read_text().splitlines() if l.startswith("|")) if len(c) == 3}
    count, refused = {"proved": 0, "not proved": 0, "client": 0}, 0
    for title, questions in QUESTIONS:
        print(f"\n{title}")
        for q in questions:
            state, evidence = rows.get(q, ("", ""))
            problem = why_not(state, evidence)
            refused += bool(problem)
            if not problem:
                count[state] += 1
            print(f"  {state or '-':<11} {q[:84]:<86} {'<- ' + problem if problem else ''}")
    print(f"\nREADY proved={count['proved']} not_proved={count['not proved']} client={count['client']} refused={refused}")


if __name__ == "__main__":
    main()
