# Working on Professor_Lauda

- This is Andres's iRacing coach. The sim PC folder `D:\iRacingCoach` is a clone of this repository, and the launcher pulls `main` on every Start, so whatever is pushed to `main` is what he drives with next. Push to `main` only code that has been replay-tested.
- Before pushing a change to the coach: replay real sessions with the old and new versions (`tests/regress.py`) and explain every difference. Corner tables must stay identical unless the change is meant to alter them. Needs `pip install pyirsdk` and .ibt files (staged from `C:\Users\ainop\Documents\iRacing\telemetry` through the device bridge, or attached).
- Bump `REVISION` in `coach/base.py`, add the change list at the top of the docstring in `coach/__init__.py`, and commit with a message that starts "Rev X.Y: ". (Tags cannot be pushed from the cloud session; the commit message is the version marker.)
- Never commit his data: references, cars, settings, keys, voices, logs, replays, .ibt files (see `.gitignore`).
- Plain English: he is a native Spanish speaker reading English. Short sentences, no jargon in anything he reads (spoken cues, launcher messages, summaries).
- Project notes, ratings and the charter live in the claude.ai project "iRacing Driving Simulator", not here.
