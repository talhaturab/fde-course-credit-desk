"""Copies Monday's finished triage into app/triage/ and its tests into tests/.

    docker compose exec app python -m given.monday.adopt

It never overwrites a file of yours: a file that already exists is left alone and
named in the output. Read every file it copies; from now on they are your code.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def main() -> None:
    copied, kept = [], []
    pairs = [(p, ROOT / "app/triage" / p.name) for p in sorted((HERE / "triage").glob("*.py")) if p.name != "__init__.py"]
    pairs += [(p, ROOT / "tests" / p.name.replace("tests_for_", "test_")) for p in sorted((HERE / "tests").glob("*.py"))]
    for source, target in pairs:
        if target.exists():
            kept.append(target.relative_to(ROOT).as_posix())
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source.read_text().replace("from given.monday.triage", "from app.triage"))
        copied.append(target.relative_to(ROOT).as_posix())
    print("copied:", ", ".join(copied) or "nothing")
    print("left alone (already yours):", ", ".join(kept) or "nothing")
    print("\nThe two routes are not copied, because app/main.py is yours. They are in given/monday/routes.txt.")
    print("tests/test_routes.py passes once those routes are in app/main.py.")


if __name__ == "__main__":
    try:
        main()
    except OSError as err:
        if err.errno != 30:  # 30: the folder is read-only in this container (since Friday)
            raise
        raise SystemExit("This container may not write into your folder. Run it in the one that may:\n"
                         "  docker compose run --rm tools python -m given.monday.adopt " + " ".join(sys.argv[1:]))
