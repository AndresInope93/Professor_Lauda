"""Replay the same .ibt files with two versions of the coach and show what differs.

  python tests/regress.py OLD_DIR NEW_DIR file1.ibt [file2.ibt ...]

OLD_DIR and NEW_DIR each hold run_coach.py (or a coach_rev*.py) and the coach folder, for
example a second clone checked out at an older tag. Each version replays the files with
--replay (no voice, no overlay, as fast as the PC can), then the summaries and corner tables
are compared after removing dates, times and CPU figures. Identical corner tables mean the
coaching is the same; any other line that differs is listed for a person to judge.
Needs pyirsdk and PyYAML (pip install pyirsdk).
"""
import difflib
import glob
import re
import subprocess
import sys
from pathlib import Path


def entry(folder):
    if (folder / "run_coach.py").exists():
        return folder / "run_coach.py"
    found = sorted(folder.glob("coach_rev*.py"),
                   key=lambda p: tuple(int(x) for x in re.findall(r"\d+", p.stem)))
    if not found:
        raise SystemExit(f"No coach in {folder}")
    return found[-1]


def norm(text):
    text = re.sub(r"\d{4}-\d{2}-\d{2}[_ ]\d{2}:?\d{2}:?\d{2}", "TS", text)
    text = re.sub(r"(CPU|cpu)[^\n]*", "CPU", text)
    text = re.sub(r"(revision|Revision|rev) \d+\.\d+", "REV", text)
    text = re.sub(r"Date: .*|Agent running: .*|FPS on track.*", "X", text)
    text = re.sub(r"replays[\\/][^\\/\s]+", "REPLAY", text)
    return text.splitlines()


def run(folder, files):
    before = set(glob.glob(str(folder / "replays" / "*")))
    out = subprocess.run([sys.executable, str(entry(folder)), "--replay", *files],
                         cwd=folder, capture_output=True, text=True, errors="replace")
    if "Traceback" in out.stdout + out.stderr:
        print(out.stdout[-3000:], out.stderr[-3000:])
        raise SystemExit(f"{folder}: the replay crashed")
    new = sorted(set(glob.glob(str(folder / "replays" / "*"))) - before)
    if not new:
        raise SystemExit(f"{folder}: no replay folder written")
    logs = Path(new[-1]) / "logs"
    result = {}
    for kind in ("summary.txt", "corners.csv"):
        for k, f in enumerate(sorted(logs.glob(f"coach_*_{kind}"))):
            result[f"{kind}{k}"] = norm(f.read_text(encoding="utf-8", errors="replace"))
    return result


def main():
    if len(sys.argv) < 4:
        raise SystemExit(__doc__)
    old, new, files = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3:]
    a, b = run(old, files), run(new, files)
    total = 0
    for key in sorted(set(a) | set(b)):
        diff = [l for l in difflib.unified_diff(a.get(key, []), b.get(key, []), lineterm="", n=0)
                if l[:1] in "+-" and l[:3] not in ("+++", "---")]
        total += len(diff)
        print(f"{key}: {'same' if not diff else f'{len(diff)} lines differ'}")
        for line in diff[:40]:
            print("   ", line[:200])
    print("Corner tables identical." if not any(k.startswith("corners") and a.get(k) != b.get(k)
                                                  for k in set(a) | set(b)) else "CORNER TABLES DIFFER.")
    return 0 if total == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
