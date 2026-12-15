"""
iRacing Live Feedback Agent - Phase 1: build a reference lap
=============================================================

Reads one or more .ibt telemetry files, finds your fastest clean lap (no pit
road, no incident point, no wheels off the racing surface), splits
the lap into braking events, and saves a small reference file that
phase1_agent.py compares your live driving against.

Run (from the folder that holds this script)
  python build_reference.py                      newest .ibt in Documents\\iRacing\\telemetry
  python build_reference.py "path\\to\\file.ibt"   a specific file
  python build_reference.py file1.ibt file2.ibt  fastest clean lap across several files
  python build_reference.py --match fuji         all .ibt files whose name contains "fuji"

Garage 61 laps (rev 4.1)
  python build_reference.py --g61                every CSV in "Garage61 Files"
  python build_reference.py --g61 "lap.csv"      one Garage 61 lap export
  Your own laps become the lap on file when there is none yet, or when faster
  (--force to replace anyway). Other drivers' laps become the "pro" reference
  (<car>_<track>_pro.json), which the coach offers on key K.

Output: references\\<car>_<track>.json next to this script. The corner names
inside it ("name") are plain text; edit them if you want different labels.

Offline. Needs only pyirsdk (already installed for Phase 0).
"""

import argparse
import json
import struct
import sys
from pathlib import Path

GRID = 2000              # points per lap in the reference
FULL_THROTTLE = 0.95
OFF_THROTTLE = 0.50      # below this, or on the brake, counts as "in a corner"
MIN_EVENT_S = 0.25       # shorter than this off the throttle is not an event
JOIN_GAP_S = 0.5         # two events closer than this are one
ENTRY_LEAD_S = 0.5       # a corner starts this long before the reference brake or lift point
EXIT_HOLD_S = 0.5        # full throttle must hold this long to count as the exit
EXIT_FALLBACK_S = 1.0    # with no upshift on the exit, the cue comes this long after full throttle
UPSHIFT_WINDOW_S = 3.0   # how long after full throttle to look for the first upshift
CUE_DELAY_S = 1.0        # the cue comes this long after that point, where the straight allows
MIN_TALK_S = 1.5         # full-throttle time needed after the cue point; less and the
                         # corner is joined with the next one
TELEMETRY_DIR = Path.home() / "Documents" / "iRacing" / "telemetry"
G61_DIR = Path(__file__).resolve().parent / "Garage61 Files"
G61_ME = "Andres Inope"          # laps by this driver are yours; anyone else's is a pro reference
# Garage 61 names -> iRacing keys. A track not listed here is matched by the coach the first
# time you drive it (by its display name), and the file is renamed then.
G61_CARS = {"BMW M4 GT3 EVO": "bmwm4gt3", "Radical SR10": "radicalsr10", "Ford Mustang GT3": "fordmustanggt3",
            "FIA F4": "formulair04", "Porsche 911 GT3 R (992)": "porsche992rgt3"}
G61_TRACKS = {"Autodromo Nazionale Monza (Grand Prix)": "monza full"}


# ------------------------------------------------------------------ ibt read

def session_info(path):
    """Track, car and track length (m) from the .ibt header. Falls back to the file name."""
    track = car = length = None
    try:
        import yaml
        with open(path, "rb") as f:
            head = f.read(112)
            length, offset = struct.unpack_from("<ii", head, 16)
            f.seek(offset)
            text = f.read(length).split(b"\x00")[0].decode("cp1252", "replace")
        info = yaml.safe_load(text)
        track = info["WeekendInfo"]["TrackName"]
        try:
            length = round(float(str(info["WeekendInfo"]["TrackLength"]).split()[0]) * 1000)
        except Exception:
            length = None
        idx = info["DriverInfo"]["DriverCarIdx"]
        for d in info["DriverInfo"]["Drivers"]:
            if d["CarIdx"] == idx:
                car = d["CarPath"]
    except Exception:
        pass
    if not track or not car:
        stem = Path(path).stem.rsplit(" ", 2)[0]      # drop date and time
        car_guess, _, track_guess = stem.partition("_")
        car = car or car_guess
        track = track or track_guess
    return str(track), str(car), length


def read_channels(path):
    import irsdk
    ibt = irsdk.IBT()
    ibt.open(str(path))
    try:
        names = ["SessionTime", "LapDistPct", "Speed", "Throttle", "Brake", "OnPitRoad", "Gear"]
        data = {n: ibt.get_all(n) for n in names}
        for optional in ("PlayerCarMyIncidentCount", "PlayerTrackSurface"):   # to skip laps with an off
            data[optional] = ibt.get_all(optional)
    finally:
        ibt.close()
    if any(v is None for v in data.values()):
        raise ValueError("file is missing a required telemetry channel")
    return data


def find_laps(d):
    """Return clean complete laps as (lap_time, start_index, end_index, t_start, t_end)."""
    pct, t, pit = d["LapDistPct"], d["SessionTime"], d["OnPitRoad"]
    inc, surface = d.get("PlayerCarMyIncidentCount"), d.get("PlayerTrackSurface")
    wraps = []  # (index of first sample of new lap, interpolated time at the line)
    for i in range(1, len(pct)):
        if pct[i - 1] - pct[i] > 0.5:
            gap = (1.0 - pct[i - 1]) + pct[i]
            frac = (1.0 - pct[i - 1]) / gap if gap > 0 else 0.0
            wraps.append((i, t[i - 1] + frac * (t[i] - t[i - 1])))
    laps = []
    for (a, ta), (b, tb) in zip(wraps, wraps[1:]):
        if b - a < 100:
            continue
        clean = True
        for i in range(a, b):
            if pit[i] or (i > a and pct[i] < pct[i - 1] - 0.002):
                clean = False
                break
        if clean and inc is not None and inc[b - 1] is not None and inc[b - 1] > inc[a]:
            clean = False                       # an incident point on this lap
        if clean and surface is not None and any(surface[i] == 0 for i in range(a, b)):
            clean = False                       # off the racing surface on this lap
        if clean and pct[a] < 0.01 and pct[b - 1] > 0.99:
            laps.append((tb - ta, a, b, ta, tb))
    return laps


def resample(d, a, b, ta):
    """Lap samples a..b -> GRID evenly spaced points by lap distance."""
    pct = d["LapDistPct"]
    out = {"time": [], "speed": [], "throttle": [], "brake": [], "gear": []}
    src = {"speed": d["Speed"], "throttle": d["Throttle"], "brake": d["Brake"]}
    t = d["SessionTime"]
    j = a
    for k in range(GRID):
        x = k / GRID
        while j < b - 1 and pct[j + 1] < x:
            j += 1
        if pct[j] >= x or j >= b - 1:          # before the first sample, or at the end
            f, j0, j1 = 0.0, j, j
        else:
            span = pct[j + 1] - pct[j]
            f = (x - pct[j]) / span if span > 0 else 0.0
            j0, j1 = j, j + 1
        out["time"].append(round(t[j0] + f * (t[j1] - t[j0]) - ta, 4))
        out["gear"].append(int(d["Gear"][j0]))
        for name, ch in src.items():
            out[name].append(ch[j0] + f * (ch[j1] - ch[j0]))
    out["time"][0] = max(0.0, out["time"][0])
    out["speed"] = [round(v * 3.6, 1) for v in out["speed"]]      # km/h
    out["throttle"] = [round(v, 3) for v in out["throttle"]]
    out["brake"] = [round(v, 3) for v in out["brake"]]
    return out


# ----------------------------------------------------------- Garage 61 laps

def g61_info(path):
    """(driver, car name, track display name, lap time) from a Garage 61 export's file name:
    Garage 61 - <driver> - <car> - <track (config)> - <m>.<ss>.<mmm> - <id>.csv"""
    parts = Path(path).stem.split(" - ")
    if len(parts) < 6 or parts[0] != "Garage 61":
        raise ValueError("not a Garage 61 lap export (unexpected file name)")
    driver, car, track, lap = parts[1], parts[2], " - ".join(parts[3:-2]), parts[-2]
    m, s, ms = lap.split(".")
    return driver, car, track, int(m) * 60 + int(s) + int(ms) / 1000


def read_g61(path):
    """A Garage 61 lap CSV (60 samples a second, one lap) as the channels read_channels gives,
    plus the index range, the time at the start line and the lap length in metres."""
    import csv
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if len(rows) < 600:
        raise ValueError("too few samples for a lap")
    pct = [float(r["LapDistPct"]) for r in rows]
    # the export starts just after the line and may end just after it: make the lap run 0 -> 1
    if pct[0] > 0.5:
        pct[0] -= 1.0
    for i in range(len(pct) - 1, len(pct) // 2, -1):
        if pct[i] < 0.5:
            pct[i] += 1.0
        else:
            break
    t = [i / 60.0 for i in range(len(rows))]
    d = {"SessionTime": t, "LapDistPct": pct,
         "Speed": [float(r["Speed"]) for r in rows],
         "Throttle": [float(r["Throttle"]) for r in rows],
         "Brake": [float(r["Brake"]) for r in rows],
         "Gear": [int(float(r["Gear"])) for r in rows],
         "OnPitRoad": [False] * len(rows)}
    span = pct[1] - pct[0]
    ta = t[0] - (pct[0] / span) * (t[1] - t[0]) if span > 0 else 0.0     # time at the line
    length = sum(d["Speed"]) / 60.0 / max(pct[-1] - pct[0], 0.5)
    return d, 0, len(rows), ta, round(length, 1)


def import_g61(path, out_dir, force=False):
    driver, car_name, display, lap_time = g61_info(path)
    car = G61_CARS.get(car_name)
    if car is None:
        print(f"  skipped (car not known to the coach yet: {car_name}): {Path(path).name}")
        return None
    track = G61_TRACKS.get(display)
    mine = driver == G61_ME
    data, a, b, ta, length = read_g61(path)
    ref = resample(data, a, b, ta)
    segments = build_segments(ref, lap_time)
    suffix = "" if mine else "_pro"
    name = f"{car}_{track}{suffix}.json" if track else f"{car}_g61 {display}{suffix}.json"
    out_path = out_dir / name
    own_file = out_dir / f"{car}_{track}.json" if track else None
    names_from = own_file if own_file is not None and own_file.exists() else (out_path if out_path.exists() else None)
    if names_from is not None:
        try:
            old = json.loads(names_from.read_text(encoding="utf-8"))
            if mine and out_path == names_from and old.get("lap_time", 1e9) <= lap_time and not force:
                print(f"  kept the lap on file ({fmt(old['lap_time'])} is not slower than {fmt(lap_time)}): "
                      f"{Path(path).name}")
                return None
            for seg in segments:                       # corner names from your own reference
                for o in old["segments"]:
                    if "apex_pct" in o and "apex_pct" in seg and abs(o["apex_pct"] - seg["apex_pct"]) < 0.01:
                        seg["name"] = o["name"]
            for m, seg in enumerate(segments):
                if seg.get("kind") == "straight":
                    seg["name"] = f"After {segments[m - 1]['name']}"
        except Exception:
            pass
    out = {"track": track or "", "car": car, "track_length_m": length, "lap_time": round(lap_time, 3),
           "source": f"Garage 61: {driver}, {fmt(lap_time)}", "driver": driver, "g61_file": Path(path).name,
           "track_display": display, "grid": GRID, "segments": segments, **ref}
    if track is None:
        out["pending_track_key"] = True          # the coach renames it the first time you drive here
    out_path.write_text(json.dumps(out), encoding="utf-8")
    kind = "lap on file" if mine else f"pro reference ({driver})"
    print(f"  {kind}: {car_name} at {display}, {fmt(lap_time)} -> {out_path.name}")
    return out_path


# ------------------------------------------------------------------- corners

def lap_time_between(ref, i0, i1, lap_time):
    """Reference time from grid index i0 forward to i1 (wraps past the line)."""
    t = ref["time"]
    return t[i1] - t[i0] if i1 >= i0 else lap_time - t[i0] + t[i1]


def build_segments(ref, lap_time):
    """Split the lap into braking events.

    An event starts where you come off the throttle (brake or lift) and ends at
    the cue point on the exit: the first upshift once you are back on full
    throttle. Events with no room to talk between them are joined into one.
    Each event gives two timed pieces: the corner itself (spoken at the cue
    point) and the straight after it (logged, never spoken)."""
    n = GRID
    thr, brk, spd, gear = ref["throttle"], ref["brake"], ref["speed"], ref["gear"]
    origin = max(range(n), key=lambda i: spd[i])        # start the search at top speed
    at = lambda step: (origin + step) % n               # step along the lap -> grid index
    span = lambda s0, s1: lap_time_between(ref, at(s0), at(s1), lap_time) if s1 > s0 else 0.0

    # 1. runs off the throttle
    off = [brk[at(k)] >= 0.05 or thr[at(k)] < OFF_THROTTLE for k in range(n)]
    runs, start = [], None
    for k in range(n + 1):
        on = k < n and off[k]
        if on and start is None:
            start = k
        if not on and start is not None:
            runs.append([start, k - 1])
            start = None
    joined = []
    for run in runs:
        if joined and span(joined[-1][1], run[0]) < JOIN_GAP_S:
            joined[-1][1] = run[1]
        else:
            joined.append(run)
    events = [r for r in joined if span(r[0], r[1]) >= MIN_EVENT_S]
    if len(events) < 2:
        raise ValueError("fewer than two braking events found in the reference lap")

    # 2. cue point for each event: first upshift on the exit
    def cue_point(end_step, limit_step, early=False):
        k = end_step + 1
        while k < limit_step:
            if thr[at(k)] >= FULL_THROTTLE:
                hold = k
                while hold < limit_step and thr[at(hold)] >= FULL_THROTTLE:
                    hold += 1
                if span(k, hold - 1) >= EXIT_HOLD_S or hold >= limit_step:
                    cue = None
                    for q in range(k + 1, hold if not early else k):
                        if span(k, q) > UPSHIFT_WINDOW_S:
                            break
                        if gear[at(q)] > gear[at(q - 1)]:
                            cue = q
                            break
                    if cue is None:
                        cue = k
                        while cue < hold - 1 and span(k, cue) < (EXIT_HOLD_S if early else EXIT_FALLBACK_S):
                            cue += 1
                    return cue
                k = hold
            k += 1
        return None

    # 3. join events that leave no room to talk
    merged = []
    k = 0
    while k < len(events):
        first, last = events[k][0], events[k][1]
        while True:
            nxt = events[k + 1][0] if k + 1 < len(events) else events[0][0] + n
            cue = cue_point(last, nxt)
            if cue is not None and span(cue, nxt) - ENTRY_LEAD_S >= MIN_TALK_S:
                break
            sooner = cue_point(last, nxt, early=True)     # short straight: speak a little sooner
            if sooner is not None and span(sooner, nxt) - ENTRY_LEAD_S >= MIN_TALK_S:
                cue = sooner
                break
            if k + 1 >= len(events):                      # last event runs into the first
                cue = cue if cue is not None else last
                break
            k += 1
            last = events[k][1]
        base = cue                                        # let the exit develop before speaking
        while cue < nxt - 1 and span(base, cue) < CUE_DELAY_S \
                and span(cue + 1, nxt) - ENTRY_LEAD_S >= MIN_TALK_S:
            cue += 1
        merged.append((first, last, cue))
        k += 1

    # 4. corner and straight pieces
    entries = []
    for m, (first, last, cue) in enumerate(merged):
        entry = first
        floor = merged[m - 1][2] + 1 if m else merged[-1][2] + 1 - n
        while entry > floor and span(entry, first) < ENTRY_LEAD_S:
            entry -= 1
        entries.append(entry)
    segments = []
    for m, (first, last, cue) in enumerate(merged):
        apex = min(range(first, cue + 1), key=lambda q: spd[at(q)])
        segments.append({
            "name": f"Corner {m + 1}", "kind": "corner", "speak": True,
            "start_pct": round(at(entries[m]) / n, 5), "end_pct": round(at(cue) / n, 5),
            "ref_time": round(span(entries[m], cue), 3),
            "apex_pct": round(at(apex) / n, 4), "min_speed_kph": spd[at(apex)],
            "brake_pct": round(at(first) / n, 4),
        })
        nxt = entries[m + 1] if m + 1 < len(merged) else entries[0] + n
        segments.append({
            "name": f"After Corner {m + 1}", "kind": "straight", "speak": False,
            "start_pct": round(at(cue) / n, 5), "end_pct": round(at(nxt) / n, 5),
            "ref_time": round(span(cue, nxt), 3),
        })
    # number the corners from the start/finish line
    first_corner = min(range(0, len(segments), 2), key=lambda q: segments[q]["apex_pct"])
    segments = segments[first_corner:] + segments[:first_corner]
    for m in range(0, len(segments), 2):
        segments[m]["name"] = f"Corner {m // 2 + 1}"
        segments[m + 1]["name"] = f"After Corner {m // 2 + 1}"
    return segments


# ---------------------------------------------------------------------- main

def segment_times(d, a, b, segments):
    """Time through each segment that lies inside lap a..b (not the one that crosses the line)."""
    pct, t = d["LapDistPct"], d["SessionTime"]

    def cross(x):
        for k in range(a + 1, b):
            if pct[k - 1] <= x < pct[k]:
                return t[k - 1] + (x - pct[k - 1]) / (pct[k] - pct[k - 1]) * (t[k] - t[k - 1])
        return None

    out = {}
    for m, seg in enumerate(segments):
        if seg["start_pct"] >= seg["end_pct"]:
            continue
        t0, t1 = cross(seg["start_pct"]), cross(seg["end_pct"])
        if t0 is not None and t1 is not None and t1 > t0:
            out[m] = t1 - t0
    return out


def build_ideal(base, paths, key):
    """Best of each corner: every segment of the base reference taken from the clean lap that was
    fastest through it, stitched into one lap. The segment that crosses the line stays from the base
    lap. Returns the ideal reference, or None."""
    segments = base["segments"]
    best = {}     # segment index -> (seconds, path, a, b, ta)
    for path in paths:
        if session_info(path) != key:
            continue
        try:
            data = read_channels(path)
        except Exception:
            continue
        for lap_time, a, b, ta, tb in find_laps(data):
            for m, seconds in segment_times(data, a, b, segments).items():
                if m not in best or seconds < best[m][0]:
                    best[m] = (seconds, path, a, b, ta)
        del data
    if not best:
        return None
    grid = base["grid"]
    arrays = {name: list(base[name]) for name in ("time", "speed", "throttle", "brake", "gear")}
    sources = {}
    cache = {}
    for m, (seconds, path, a, b, ta) in best.items():
        if (path, a) not in cache:
            data = read_channels(path)
            cache[(path, a)] = resample(data, a, b, ta)
            del data
        lap = cache[(path, a)]
        seg = segments[m]
        i0, i1 = int(round(seg["start_pct"] * grid)), int(round(seg["end_pct"] * grid))
        for name in ("speed", "throttle", "brake", "gear"):
            arrays[name][i0:i1] = lap[name][i0:i1]
        sources[m] = (seconds, Path(path).name, lap)
    # times: walk the segments in order and lay each one's own time profile end to end
    new_segments = [dict(seg) for seg in segments]
    wrap = [seg for seg in segments if seg["start_pct"] >= seg["end_pct"]]
    # the lap starts inside the segment that crosses the line: its first part is the base lap's
    clock = base["time"][int(round(wrap[0]["end_pct"] * grid)) % grid] if wrap else 0.0
    times = [0.0] * grid
    order = sorted(range(len(segments)), key=lambda m: segments[m]["start_pct"])
    for m in order:
        seg = new_segments[m]
        i0, i1 = int(round(seg["start_pct"] * grid)), int(round(seg["end_pct"] * grid))
        if seg["start_pct"] >= seg["end_pct"]:
            continue
        source = sources.get(m)
        profile = source[2]["time"] if source else base["time"]
        start = profile[i0]
        for k in range(i0, i1):
            times[k] = clock + profile[k] - start
        seconds = (profile[i1] - start) if i1 < grid else (source[0] if source else seg["ref_time"])
        if source:
            seconds = source[0]
            seg["source"] = source[1]
        seg["ref_time"] = round(seconds, 3)
        clock += seconds
        if seg.get("kind") == "corner":
            lo = min(range(i0, i1), key=lambda k: arrays["speed"][k])
            seg["min_speed_kph"] = arrays["speed"][lo]
            seg["apex_pct"] = lo / grid
    # the segment over the line: base lap, from its start to the end of the lap and on to its end
    for m in order:
        seg = new_segments[m]
        if seg["start_pct"] < seg["end_pct"]:
            continue
        i0, i1 = int(round(seg["start_pct"] * grid)), int(round(seg["end_pct"] * grid))
        for k in range(i0, grid):
            times[k] = clock + base["time"][k] - base["time"][i0]
        for k in range(0, i1):
            times[k] = base["time"][k] - base["time"][0]
    lap_time = round(sum(seg["ref_time"] for seg in new_segments), 3)
    # the part of the wrap segment before the line was laid at the end; shift the lap so it starts at 0
    arrays["time"] = [round(v, 4) for v in times]
    out = dict(base)
    out.update(arrays)
    out["segments"] = new_segments
    out["lap_time"] = lap_time
    out["source"] = f"best of each corner from {len(set(p for _, p, _, _, _ in best.values()))} files"
    out["kind"] = "ideal"
    return out


def fmt(seconds):
    m = int(seconds // 60)
    return f"{m}:{seconds - 60 * m:06.3f}"


def main():
    parser = argparse.ArgumentParser(description="Build a reference lap from .ibt telemetry")
    parser.add_argument("files", nargs="*", help=".ibt files (default: newest in the telemetry folder)")
    parser.add_argument("--match", help="use every .ibt in the telemetry folder whose name contains this text")
    parser.add_argument("--out", help="output folder (default: references next to this script)")
    parser.add_argument("--ideal", action="store_true",
                        help="also build the best-of-each-corner reference (always on with several files)")
    parser.add_argument("--g61", action="store_true", help="the files are Garage 61 lap CSVs "
                        "(no files: every CSV in the Garage61 Files folder)")
    parser.add_argument("--force", action="store_true", help="with --g61: replace your lap on file even if faster")
    args = parser.parse_args()

    if args.g61:
        out_dir = Path(args.out) if args.out else Path(__file__).resolve().parent / "references"
        out_dir.mkdir(parents=True, exist_ok=True)
        paths = [Path(p) for p in args.files] or sorted(G61_DIR.glob("*.csv"))
        if not paths:
            sys.exit(f"No Garage 61 CSV files in {G61_DIR}")
        print(f"Garage 61 laps: {len(paths)}")
        for path in paths:
            try:
                import_g61(path, out_dir, args.force)
            except Exception as exc:
                print(f"  skipped ({exc}): {path.name}")
        return

    try:
        import irsdk  # noqa: F401
    except ImportError:
        sys.exit("Missing the iRacing SDK library. Run:  pip install pyirsdk")

    if args.files:
        paths = [Path(p) for p in args.files]
    else:
        found = sorted(TELEMETRY_DIR.glob("*.ibt"), key=lambda p: p.stat().st_mtime)
        if args.match:
            paths = [p for p in found if args.match.lower() in p.name.lower()]
        else:
            paths = found[-1:]
    if not paths:
        sys.exit("No .ibt files found.")

    best = None   # (lap_time, path, data, a, b, ta)
    key = None
    for path in paths:
        this_key = session_info(path)
        if key is None:
            key = this_key
        elif this_key != key:
            print(f"  skipped (different car or track): {path.name}")
            continue
        try:
            data = read_channels(path)
        except Exception as exc:
            print(f"  skipped ({exc}): {path.name}")
            continue
        laps = find_laps(data)
        if not laps:
            print(f"  no clean laps: {path.name}")
            continue
        fastest = min(laps)
        print(f"  {len(laps):>2} clean laps, fastest {fmt(fastest[0])}: {path.name}")
        if best is None or fastest[0] < best[0]:
            best = (fastest[0], path, data, fastest[1], fastest[2], fastest[3])
        del data
    if best is None:
        sys.exit("No clean lap found in the files given.")

    lap_time, path, data, a, b, ta = best
    track, car, track_length = key
    ref = resample(data, a, b, ta)
    segments = build_segments(ref, lap_time)

    out_dir = Path(args.out) if args.out else Path(__file__).resolve().parent / "references"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{car}_{track}.json"
    # keep hand-edited corner names when rebuilding the same car and track
    if out_path.exists():
        try:
            old = json.loads(out_path.read_text(encoding="utf-8"))["segments"]
            for seg in segments:
                for o in old:
                    if "apex_pct" in o and "apex_pct" in seg and abs(o["apex_pct"] - seg["apex_pct"]) < 0.01:
                        seg["name"] = o["name"]
                        if o.get("brake_names"):
                            seg["brake_names"] = o["brake_names"]
            for m, seg in enumerate(segments):
                if seg.get("kind") == "straight":
                    seg["name"] = f"After {segments[m - 1]['name']}"
        except Exception:
            pass
    out = {"track": track, "car": car, "track_length_m": track_length, "lap_time": round(lap_time, 3),
           "source": path.name, "grid": GRID, "segments": segments, **ref}
    out_path.write_text(json.dumps(out), encoding="utf-8")
    ideal = None
    if len(paths) > 1 or args.ideal:
        try:
            ideal = build_ideal(json.loads(out_path.read_text(encoding="utf-8")), paths, key)
        except Exception as exc:
            print(f"  best-of-each-corner reference not built: {exc}")
        if ideal:
            ideal_path = out_dir / f"{car}_{track}_ideal.json"
            ideal_path.write_text(json.dumps(ideal), encoding="utf-8")

    print()
    print(f"Reference: {car} at {track}, {fmt(lap_time)} from {path.name}")
    print(f"{'braking event':<18}{'starts':>8}{'cue at':>8}{'time':>8}{'min km/h':>10}{'then straight':>15}")
    for m in range(0, len(segments), 2):
        c, st = segments[m], segments[m + 1]
        print(f"{c['name']:<18}{c['start_pct'] * 100:>7.1f}%{c['end_pct'] * 100:>7.1f}%"
              f"{c['ref_time']:>8.3f}{c['min_speed_kph']:>10.0f}{st['ref_time']:>13.1f} s")
    print(f"\nSaved: {out_path}")
    if ideal:
        print(f"\nBest of each corner: {fmt(ideal['lap_time'])} ({lap_time - ideal['lap_time']:.3f} s under the lap)")
        for seg in ideal["segments"]:
            if seg.get("kind") == "corner":
                print(f"  {seg['name']:<20}{seg['ref_time']:>8.3f}  {seg.get('source', 'reference lap')}")
        print(f"Saved: {ideal_path}")


if __name__ == "__main__":
    main()
