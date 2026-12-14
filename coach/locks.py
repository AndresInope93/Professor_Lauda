"""locks: from coach_rev4.6.py (rev 5.0 split)."""
from .base import *  # noqa: F401,F403


def ibt_lockups(path, reference, irsdk_module):
    """Lock-ups in a telemetry file, from the wheel speeds iRacing writes there (not sent live).
    Returns (laps driven, {corner: {"laps": n, "events": n, "wheels": {wheel: n}, "longest_s": s}})."""
    import numpy as np
    ibt = irsdk_module.IBT()
    ibt.open(str(path))
    try:
        if "LFspeed" not in (ibt.var_headers_names or []):
            return 0, None
        def get(name):
            x = np.array(ibt.get_all(name), dtype=float)
            return x[:, -1] if x.ndim > 1 else x
        v, brake, pct, lapc = get("Speed"), get("Brake"), get("LapDistPct"), get("LapCompleted")
        wheels = {w: get(f"{w}speed") for w in ("LF", "RF", "LR", "RR")}
    finally:
        try:
            ibt.close()
        except Exception:
            pass
    segs = [x for x in (reference or {}).get("segments", []) if x.get("kind") == "corner"]

    def corner_at(p):
        for seg in segs:
            a, b = seg["start_pct"] - 0.03, seg["end_pct"]
            if (a <= p <= b) or (a < 0 and p >= 1 + a):
                return seg["name"]
        return "between corners"
    braking = (brake > 0.2) & (v > 15)
    out = {}
    for w, ws in wheels.items():
        slip = ws / np.maximum(v, 1.0) - 1.0
        idx = np.where(braking & (slip < -LOCK_SLIP))[0]
        if not len(idx):
            continue
        for run_ in np.split(idx, np.where(np.diff(idx) > 2)[0] + 1):
            if len(run_) < LOCK_MIN_SAMPLES:
                continue
            k = run_[0]
            name = corner_at(float(pct[k]))
            row = out.setdefault(name, {"laps": set(), "events": 0, "wheels": {}, "longest_s": 0.0})
            row["laps"].add(int(lapc[k]))
            row["events"] += 1
            row["wheels"][w] = row["wheels"].get(w, 0) + 1
            row["longest_s"] = max(row["longest_s"], len(run_) / 60.0)
    for row in out.values():
        row["laps"] = len(row["laps"])
    laps = int(lapc.max() - lapc[np.argmax(v > 15)]) if len(lapc) else 0
    return max(0, laps), out


def lock_report(here, car_key, track_key, reference, started, irsdk_module, log):
    """Read this run's telemetry files for lock-ups; save them for the warnings next time."""
    folder = Path.home() / "Documents" / "iRacing" / "telemetry"
    files = [p for p in folder.glob(f"{car_key}_{track_key} *.ibt") if p.stat().st_mtime >= started - 60]
    if not files:
        return
    laps, found = 0, {}
    for path in sorted(files):
        try:
            n, rows = ibt_lockups(path, reference, irsdk_module)
        except Exception as exc:
            log(f"Lock-up check skipped for {path.name}: {exc}")
            continue
        if rows is None:
            log("Lock-ups: no wheel speeds in the telemetry file")
            return
        laps += n
        for name, row in rows.items():
            have = found.setdefault(name, {"laps": 0, "events": 0, "wheels": {}, "longest_s": 0.0})
            have["laps"] += row["laps"]
            have["events"] += row["events"]
            have["longest_s"] = max(have["longest_s"], row["longest_s"])
            for w, c in row["wheels"].items():
                have["wheels"][w] = have["wheels"].get(w, 0) + c
    if not found:
        log(f"Lock-ups (wheel speeds in the telemetry file): none in {laps} laps")
    else:
        rows = sorted(found.items(), key=lambda i: -i[1]["laps"])
        log("Lock-ups (wheel speeds in the telemetry file, wheel 15% slower than the car for 0.07 s+): "
            + "; ".join(f"{name}: {r['laps']} of {laps} laps, mostly "
                        f"{WHEEL_NAMES[max(r['wheels'], key=r['wheels'].get)]}, longest {r['longest_s']:.2f} s"
                        for name, r in rows))
    if laps >= 5:
        data = {"updated": datetime.now().strftime("%Y-%m-%d %H:%M"), "laps": laps,
                "corners": {name: {"laps": r["laps"], "events": r["events"], "longest_s": round(r["longest_s"], 2),
                                   "wheel": max(r["wheels"], key=r["wheels"].get)}
                            for name, r in found.items() if name != "between corners"}}
        (here / "cars" / f"{car_key}_{track_key}_locks.json").write_text(json.dumps(data, indent=1),
                                                                          encoding="utf-8")


def lock_warnings(here, car_key, track_key):
    """Corners that locked on enough laps last time: {corner: wheel name}."""
    path = here / "cars" / f"{car_key}_{track_key}_locks.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    laps = max(1, int(data.get("laps", 1)))
    return {name: WHEEL_NAMES.get(row.get("wheel"), "a front")
            for name, row in data.get("corners", {}).items()
            if row.get("laps", 0) >= LOCK_WARN_LAPS and row.get("laps", 0) / laps >= LOCK_WARN_SHARE}


def warn_points(reference, min_straight_s=2.5):
    """Corner name -> lap position where its warning is spoken: the start of the last straight
    before it that is long enough to talk on."""
    segs = (reference or {}).get("segments", [])
    out = {}
    for i, seg in enumerate(segs):
        if seg.get("kind") != "corner":
            continue
        for k in range(1, len(segs)):
            before = segs[(i - k) % len(segs)]
            if before.get("kind") == "straight" and (before.get("ref_time") or 0) >= min_straight_s:
                out[seg["name"]] = before["start_pct"]
                break
    return out


def crossed(prev, now, point):
    """The lap position went past point between two ticks (handles the line)."""
    if prev is None or now is None:
        return False
    if now >= prev:
        return prev < point <= now
    return point > prev or point <= now
