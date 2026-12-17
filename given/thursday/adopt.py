"""Copies Thursday's finished files into app/ and its tests into tests/.

    docker compose run --rm tools python -m given.thursday.adopt              only what you do not have
    docker compose run --rm tools python -m given.thursday.adopt --replace    and put Thursday's version in
                                                                         place of a file of yours that differs

It never loses a file of yours. Without --replace a file that exists is left alone, and named when it
differs from Thursday's. With --replace yours is kept beside it, with .mine at the end of its name.
Read every file it copies; from now on they are your code.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def pairs() -> list[tuple[Path, Path]]:
    out = [(p, ROOT / "app" / p.relative_to(HERE / "app")) for p in sorted((HERE / "app").rglob("*.py"))]
    return out + [(p, ROOT / "tests" / p.name.replace("tests_for_", "test_")) for p in sorted((HERE / "tests").glob("*.py"))]


def free_name(path: Path) -> Path:
    """loop.py.mine, or loop.py.mine2 when that exists: an earlier copy is never written over."""
    n, out = 1, path.with_name(path.name + ".mine")
    while out.exists():
        n += 1
        out = path.with_name(f"{path.name}.mine{n}")
    return out


def main() -> None:
    replace = "--replace" in sys.argv[1:]
    copied, replaced, different = [], [], []
    for source, target in pairs():
        name, text = target.relative_to(ROOT).as_posix(), source.read_text()
        if target.exists():
            if target.read_text() == text:
                continue
            if not replace:
                different.append(name)
                continue
            kept = free_name(target)
            target.rename(kept)
            replaced.append(f"{name} (yours is now {kept.name})")
        else:
            copied.append(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    print("copied:", ", ".join(copied) or "nothing")
    if replace:
        print("replaced:", ", ".join(replaced) or "nothing")
    else:
        print("left alone, and different from Thursday's finished version:", ", ".join(different) or "nothing")
        if different:
            print("If your Thursday is not working, run this again with --replace: yours are kept as .mine files.")


if __name__ == "__main__":
    try:
        main()
    except OSError as err:
        if err.errno != 30:  # 30: the folder is read-only in this container (since Friday)
            raise
        raise SystemExit("This container may not write into your folder. Run it in the one that may:\n"
                         "  docker compose run --rm tools python -m given.thursday.adopt " + " ".join(sys.argv[1:]))
