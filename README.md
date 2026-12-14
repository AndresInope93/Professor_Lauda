# Professor_Lauda

iRacing live feedback and analysis coaching agent: a voice and overlay coach that runs beside iRacing on the sim PC, plus the tools to replay and check sessions.

## What is here

| Path | What it is |
|---|---|
| `run_coach.py` | Starts the coach. `python run_coach.py --replay file.ibt` replays saved telemetry instead. |
| `coach/` | The coach, one file per part. Version history is in `coach/__init__.py`; the version number is `REVISION` in `coach/base.py`. |
| `iRacingCoach.pyw` | The launcher window: Start / Stop, Move overlay, Replay session, History, voice. Every Start pulls the newest version from this repository first. |
| `tests/regress.py` | Replays the same .ibt files with two versions and shows what changed. |

Not in git (they stay on the sim PC and an update never touches them): `references/`, `cars/`, `settings.json`, `keys.json`, `voices/`, `logs/`, `replays/`, the old `coach_rev*.py` copies, and `build_reference.py`, `tyre_model.py` and `keytest.py` until they are added.

## Setting up the sim PC (once)

1. Install Git for Windows (signed, so Smart App Control lets it run). In PowerShell: `winget install --id Git.Git -e`. Close and reopen the console afterwards.
2. In a console:
   ```
   cd /d D:\iRacingCoach
   git init -b main
   git remote add origin https://github.com/AndresInope93/Professor_Lauda.git
   git fetch origin
   git checkout -f -B main --track origin/main
   ```
   The first `fetch` opens a GitHub sign-in in the browser (the repository is private); Windows then remembers it. `checkout -f` writes the code files over any copies already in the folder. Files git does not track (references, cars, settings, voices, logs) are left as they are.
3. Open the launcher as usual. The title shows `run_coach.py (rev 5.0)`.

## Updates and going back

- Claude pushes each new version here as a commit whose message starts with its number ("Rev 5.1: ..."). The next Start in the launcher pulls it.
- History in the launcher lists the versions with their short ids (for example `a568b70  14 Dec 06:52  Rev 5.0: ...`).
- To go back to a version: `git checkout a568b70` (its id) in the folder; the launcher does not update while you are on an older version. To return to the newest: `git checkout main`, then Start.
- If the pull refuses ("local changes"), a code file was edited on the PC: `git status` shows which; `git checkout -- <file>` undoes the edit.
- The old single-file coaches (`coach_rev4.6.py` and earlier) still work: rename `run_coach.py` and the launcher starts the newest `coach_rev*.py`.
