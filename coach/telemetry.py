"""telemetry: from coach_rev4.6.py (rev 5.0 split)."""
from .base import *  # noqa: F401,F403


OPTIONAL = {"LFspeed", "RFspeed", "LRspeed", "RRspeed", "dcBrakeBias", "dcABS", "dcTractionControl",
            "BrakeABSactive", "dpFuelFill", "PitSvFuel", "TrackWetness", "WeatherDeclaredWet", "FrameRate",
            "LFshockDefl", "RFshockDefl", "LRshockDefl", "RRshockDefl", "SteeringWheelAngleMax"}
ABSENT = set()           # of those, the ones this car doesn't send: asking costs a search every time


def set_absent(names):
    """Called at connect with the channels iRacing sends for this car (rev 5.3)."""
    ABSENT.clear()
    if names:
        ABSENT.update(OPTIONAL - set(names))


def read(ir, name, default=None):
    if name in ABSENT:
        return default
    try:
        value = ir[name]
    except Exception:
        return default
    if isinstance(value, (list, tuple)):      # some channels carry several sub-samples
        value = value[-1] if value else None
    return default if value is None else value


def describe_session(ir):
    """(track display name, car display name, track key, car key)"""
    track = car = track_key = car_key = "unknown"
    try:
        track = ir["WeekendInfo"]["TrackDisplayName"]
        track_key = ir["WeekendInfo"]["TrackName"]
        idx = ir["DriverInfo"]["DriverCarIdx"]
        for driver in ir["DriverInfo"]["Drivers"]:
            if driver["CarIdx"] == idx:
                car = driver["CarScreenName"]
                car_key = driver["CarPath"]
    except Exception:
        pass
    return str(track), str(car), str(track_key), str(car_key)


def session_kind(ir):
    """(session type, lap limit or None) of the session now running."""
    try:
        number = read(ir, "SessionNum", 0)
        for session in ir["SessionInfo"]["Sessions"]:
            if session.get("SessionNum") == number:
                laps = session.get("SessionLaps")
                laps = int(laps) if str(laps).isdigit() else None
                return str(session.get("SessionType", "")), laps
    except Exception:
        pass
    return "", None


def tank_litres(ir):
    try:
        info = ir["DriverInfo"]
        return float(info["DriverCarFuelMaxLtr"]) * float(info.get("DriverCarMaxFuelPct", 1.0))
    except Exception:
        return None


def leader_now(ir):
    """(lap fraction done, lap time) of the overall leader, from the live car arrays, or None.
    The lap time is the leader's last lap, or a little over their best when the last one was a
    pit lap or a caution lap."""
    def array(name):                        # read() keeps only the last element of a list
        try:
            value = ir[name]
        except Exception:
            return None
        return list(value) if isinstance(value, (list, tuple)) else None

    try:
        positions = array("CarIdxPosition")
        pcts = array("CarIdxLapDistPct")
        last = array("CarIdxLastLapTime")
        best = array("CarIdxBestLapTime")
        for index, position in enumerate(positions or []):
            if position != 1:
                continue
            pct = pcts[index] if pcts else -1
            lap = last[index] if last else -1
            fast = best[index] if best else -1
            if fast and fast > 0 and (not lap or lap <= 0 or lap > fast * 1.08):
                lap = fast * 1.01
            if pct is None or pct < 0 or not lap or lap <= 0:
                return None
            return pct, lap
    except Exception:
        pass
    return None


def race_length(ir):
    """(seconds or None, laps or None, leader's lap time over yours) of this event's race, from the
    session list, or None when there is no race in it."""
    try:
        for session in ir["SessionInfo"]["Sessions"]:
            if "race" not in str(session.get("SessionType", "")).lower():
                continue
            laps = str(session.get("SessionLaps"))
            laps = int(laps) if laps.isdigit() else None
            found = str(session.get("SessionTime", "")).split()
            seconds = float(found[0]) if found and found[0].replace(".", "", 1).isdigit() else None
            faster = 1.0
            try:
                info = ir["DriverInfo"]
                mine = float(info["DriverCarEstLapTime"])
                others = [float(d["CarClassEstLapTime"]) for d in info["Drivers"]
                          if not d.get("CarIsPaceCar") and not d.get("IsSpectator") and d.get("CarClassEstLapTime")]
                if mine > 0 and others:
                    faster = min(1.0, max(0.6, min(others) / mine))
            except Exception:
                pass
            return seconds, laps, faster
    except Exception:
        pass
    return None


class PitWatch:
    """Which cars have been on pit road in this race (looked at once a second)."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.stopped = set()
        self.leader = None

    def update(self, ir):
        try:
            state = read(ir, "SessionState", 0)
            on_road, positions = ir["CarIdxOnPitRoad"], ir["CarIdxPosition"]
            self.leader = None
            for index, position in enumerate(positions or []):
                if position == 1:
                    self.leader = index
                if state == 4 and on_road and on_road[index] and position and position > 0:
                    self.stopped.add(index)
        except Exception:
            self.leader = None

    def leader_to_stop(self):
        """True when the overall leader has not stopped yet (False when unknown)."""
        return self.leader is not None and self.leader not in self.stopped
