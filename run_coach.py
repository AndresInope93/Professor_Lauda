"""Professor Lauda - the iRacing coach. Starts the coach (the code is in the coach folder).

  python run_coach.py                       live
  python run_coach.py --replay file.ibt     replay saved telemetry (see coach\\replay.py)

The version is REVISION in coach\\base.py; what each version added is in coach\\__init__.py.
The launcher (iRacingCoach.pyw) runs this file and updates the folder from GitHub.
"""
from coach.cli import run_logged

if __name__ == "__main__":
    run_logged()
