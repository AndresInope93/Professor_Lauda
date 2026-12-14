"""replay: run the coach on saved .ibt files instead of live iRacing (rev 5.0).

  python run_coach.py --replay "C:\\...\\telemetry\\file.ibt" [more files]
  python run_coach.py --replay file.ibt --realtime     at driving speed, with voice and overlay

The coach runs exactly as on track: same reference, same cues, same summary. Several
files play one after another with a short "iRacing closed" gap between them, the way a
practice, qualifying and race arrive. Nothing on the PC is changed: references, car
files and settings are copied to replays\\<date>_<time>\\ and the logs are written there.
.ibt files carry no other cars, so the car-ahead warning stays silent in a replay.
"""
import re
import shutil
import struct
import sys
import time
import types
from datetime import datetime
from pathlib import Path

CHANNELS = ['WeatherDeclaredWet', 'PlayerTrackSurface', 'PlayerCarMyIncidentCount', 'LapDistPct', 'SessionTime',
            'OnPitRoad', 'Lap', 'LapLastLapTime', 'Speed', 'IsOnTrack', 'FrameRate', 'Brake', 'Throttle', 'YawRate',
            'LatAccel', 'SteeringWheelAngle', 'BrakeABSactive', 'dcBrakeBias', 'Gear', 'FuelLevel',
            'SessionTimeRemain', 'SessionLapsRemainEx', 'SessionNum', 'DisplayUnits', 'TrackWetness',
            'SessionState', 'PitSvFuel', 'dpFuelFill', 'SteeringWheelAngleMax', 'dcABS', 'dcTractionControl',
            'LFodometer', 'LongAccel', 'LFshockDefl', 'RFshockDefl', 'LRshockDefl', 'RRshockDefl'] \
    + [f'{w}wear{s}' for w in ('LF', 'RF', 'LR', 'RR') for s in 'LMR']
HZ = 60.0
GAP_TICKS = 40                   # "iRacing closed" between two files


class Clock:
    """Replay time: one tick of the file is 1/60 s, however fast the PC plays it."""

    def __init__(self):
        self.ticks = 0

    def perf_counter(self):
        return self.ticks / HZ

    def sleep(self, seconds):
        pass


def _load(real, path):
    import yaml
    ibt = real.IBT()
    ibt.open(str(path))
    with open(path, 'rb') as fh:
        hdr = struct.unpack('<6i', fh.read(24))
        fh.seek(hdr[5])
        info = yaml.safe_load(re.sub(r'[\x00-\x08]', '', fh.read(hdr[4]).decode('latin-1')))
    names = set(ibt.var_headers_names or [])
    channels = {n: ibt.get_all(n) for n in CHANNELS if n in names}
    try:
        ibt.close()
    except Exception:
        pass
    if 'Lap' not in channels:
        raise ValueError(f"{Path(path).name}: no lap channel, not a car telemetry file")
    return info, channels, len(channels['Lap'])


def make_sdk(real, paths, clock=None, realtime=False):
    """A stand-in for the irsdk module whose IRSDK plays the files."""
    files = []
    for p in paths:
        print(f"Replay: reading {Path(p).name} ...")
        files.append(_load(real, p))
        print(f"  {files[-1][2] / HZ / 60:.1f} min of telemetry")

    class ReplayIR:
        def __init__(self):
            self.i, self.f, self.wait = 0, 0, 0
            self.is_initialized = True
            self.is_connected = True
            self.var_headers_names = CHANNELS
            self._next = time.perf_counter()

        def startup(self, *args, **kwargs):
            if self.wait > 0:
                self.wait -= 1
                if clock is not None:
                    clock.ticks += 1
                if self.wait == 0:
                    self.f += 1
                    self.i = 0
                    self.is_connected = True
                    print(f"=== Replay: file {self.f + 1} of {len(files)} ===")
            return self.is_connected

        def shutdown(self):
            pass

        def freeze_var_buffer_latest(self):
            self.i += 1
            if clock is not None:
                clock.ticks += 1
            if realtime:
                self._next += 1 / HZ
                delay = self._next - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
            if self.i >= files[self.f][2]:
                if self.f + 1 < len(files):
                    self.is_connected = False
                    self.wait = GAP_TICKS
                    self.i = files[self.f][2] - 1
                else:
                    print("=== Replay: end of the last file ===")
                    raise KeyboardInterrupt

        def __getitem__(self, key):
            info, ch, n = files[self.f]
            if key == 'PlayerCarIdx':
                return 0
            if key.startswith('CarIdx'):
                return None                   # .ibt files have no other cars
            if key in ('WeekendInfo', 'DriverInfo', 'SessionInfo'):
                return info.get(key)
            if key not in ch:
                return None
            v = ch[key][min(self.i, n - 1)]
            return v[-1] if isinstance(v, list) else v

    sdk = types.ModuleType('irsdk')
    sdk.IRSDK = ReplayIR
    sdk.IBT = real.IBT
    return sdk


def workspace(here):
    """replays\\<stamp>\\ with copies of what the coach reads and writes."""
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    folder = here / "replays" / stamp
    folder.mkdir(parents=True)
    for name in ("references", "cars", "maps"):
        if (here / name).is_dir():
            shutil.copytree(here / name, folder / name,
                            ignore=shutil.ignore_patterns("archive"))
    for name in ("settings.json", "keys.json"):
        if (here / name).exists():
            shutil.copy2(here / name, folder / name)
    (folder / "logs").mkdir(exist_ok=True)
    return folder


def setup(argv, here):
    """Called before the coach starts. Returns (argv for the coach, replay folder) or None."""
    if "--replay" not in argv:
        return None
    k = argv.index("--replay")
    paths, rest = [], argv[:k]
    for a in argv[k + 1:]:
        if a.startswith("--") and not paths:
            raise SystemExit("--replay needs one or more .ibt files")
        (paths if not a.startswith("--") and not rest[k:] else rest).append(a)
    realtime = "--realtime" in rest
    rest = [a for a in rest if a != "--realtime"]
    if not paths:
        raise SystemExit("--replay needs one or more .ibt files")
    missing = [p for p in paths if not Path(p).exists()]
    if missing:
        raise SystemExit("Not found: " + ", ".join(missing))
    import irsdk as real
    from . import base
    base.REPLAY[:] = [Path(p).name for p in paths]
    clock = None if realtime else Clock()
    sdk = make_sdk(real, paths, clock, realtime)
    sys.modules['irsdk'] = sdk
    if clock is not None:                          # play as fast as the PC can
        time.perf_counter = clock.perf_counter
        time.sleep = clock.sleep
        rest += ["--no-voice", "--no-overlay"]
    from . import keys as _keys                    # the keypad belongs to iRacing, not the replay
    _keys.Keys.start = lambda self: None
    _keys.Keys.stop = lambda self: None

    def _no_keys(self):
        return iter(())
    _keys.Keys.poll = _no_keys
    folder = workspace(here)
    print(f"Replay folder: {folder}")
    return rest, folder
