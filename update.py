"""Brings a folder made from an older ZIP of the starter up to date.

You downloaded the starter as a ZIP on Monday, so you cannot `git pull`. Download
today's ZIP, unzip it beside your old folder, and from inside the NEW folder run:

    python update.py ../your-old-folder        (python3 on some laptops)

It copies the given parts into your old folder and leaves your own work alone:
- never touched: app/, .env, runs/, evals/cases/, and any file in tests/ that the
  starter does not ship;
- also never touched: your marks in evals/marks/ and your own recordings in evals/replays/;
- replaced: everything else the starter ships (given/, data/, the programs in evals/,
  compose.yaml, check.py, README.md, AGENTS.md, and the given tests).
Then, in your old folder:  docker compose up -d --build

Standard library only. It prints every file it writes, and writes nothing outside
the folder you name.
"""
import filecmp
import shutil
import sys
from pathlib import Path

NEW = Path(__file__).resolve().parent
YOURS = ("app", ".env", "runs", ".git")          # never copied into your folder
YOURS_UNDER = ("evals/cases",)                    # your own cases stay; the README there is given
SKIP = ("__pycache__", ".pytest_cache", ".DS_Store")


def shipped() -> list[Path]:
    out = []
    for path in sorted(NEW.rglob("*")):
        rel = path.relative_to(NEW)
        if not path.is_file() or rel.parts[0] in YOURS or any(part in SKIP for part in rel.parts):
            continue
        if any(rel.as_posix().startswith(prefix + "/") for prefix in YOURS_UNDER) and rel.name != "README.md":
            continue
        out.append(rel)
    return out


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    old = Path(sys.argv[1]).resolve()
    if old == NEW:
        raise SystemExit("That is this folder. Name your OLD folder, the one with your app/ and .env in it.")
    if not (old / "compose.yaml").exists() or not (old / "app").is_dir():
        raise SystemExit(f"{old} does not look like the starter: it has no compose.yaml or no app/ folder.")
    written = same = 0
    for rel in shipped():
        target = old / rel
        if target.exists() and filecmp.cmp(NEW / rel, target, shallow=False):
            same += 1
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(NEW / rel, target)
        print("updated  " + rel.as_posix())
        written += 1
    print(f"\n{written} files written, {same} already up to date. Nothing in app/, .env, runs/ or evals/cases/ was touched.")
    env = old / ".env"
    if env.exists() and any(l.strip().startswith("MODEL_FREE=") and l.strip() != "MODEL_FREE=" for l in env.read_text().splitlines()):
        print("WARN  MODEL_FREE is set in your .env. Class runs use the paid model only: leave MODEL_FREE= empty.")
    print(f"Next, in {old}:  docker compose up -d --build   and then:  docker compose restart fakes")


if __name__ == "__main__":
    main()
