"""apex: how fast is too fast at the apex, learned from your own laps (rev 5.3).

For every pass through a corner it keeps the apex speed, whether the car ran off the track
on the exit (wheels off for 0.3 s or more after the apex), and the time from the corner to the
next one. When your off passes are clearly faster at the apex than your clean ones, the corner
gets a limit, and a target: the apex speed of your quickest clean passes.

Why the apex: at Monza on 14 Dec 2026 (30 passes through Lesmo 2) steering at full throttle
was the same on off and clean laps (58 and 57 degrees); apex speed was not (143 and 138 km/h).

The passes are kept in cars\\<car>_<track>_apex.json, dry track only.
"""
from .base import *  # noqa: F401,F403


class ApexWatch:
    """Feed it every tick; it returns a finished pass: (corner, lap, apex km/h, off, seconds)."""

    def __init__(self, reference):
        self.starts = [(s["start_pct"], s["name"], s.get("min_speed_kph"))
                       for s in (reference or {}).get("segments", []) if s.get("kind") == "corner"]
        self.starts.sort()
        self.reset()

    def reset(self):
        """Pit road, a tow or a new session: the pass under way does not count."""
        self.now = None                  # the pass under way
        self.prev = None

    def _corner(self, pct):
        """The corner whose stretch (its braking point to the next one's) holds this place."""
        found = self.starts[-1]
        for row in self.starts:
            if row[0] <= pct:
                found = row
        return found

    def update(self, t, pct, kph, off, lap, incident=0):
        if not self.starts or pct is None or kph is None:
            return None
        if self.prev is not None and (pct - self.prev) % 1.0 > MAX_STEP_PCT:
            self.reset()
        moved = self.prev is not None
        self.prev = pct
        _, name, usual = self._corner(pct)
        done = None
        if self.now is not None and self.now["name"] != name:
            p = self.now
            if p["whole"] and p["min"] is not None and p["ok"]:
                done = (p["name"], p["lap"], p["min"], p["off"], t - p["t"])
            self.now = None
        if self.now is None:
            # "whole" only when we saw the car arrive at the braking point
            self.now = {"name": name, "lap": lap, "t": t, "min": None, "off": False, "since": None,
                        "held": None, "whole": moved and (done is not None or self._at_start(pct, name)),
                        "ok": True, "usual": usual}
        p = self.now
        if incident >= 2:                # a spin or contact: not a pass that says anything about speed
            p["ok"] = False
        if off:
            if p["since"] is None:
                p["since"], p["held"] = t, p["min"]
            if t - p["since"] >= SHORT_OFF_S and not p["off"]:
                p["off"] = True
                p["min"] = p["held"]     # the apex before the car ran off, not the slow-down after it
        else:
            p["since"] = None
        if not p["off"] and (p["min"] is None or kph < p["min"]):
            p["min"] = kph
        if p["min"] is not None and usual and p["min"] < 0.75 * usual:
            p["ok"] = False              # a cool-down lap, a spin or heavy traffic
        return done

    def _at_start(self, pct, name):
        return any(n == name and (pct - s) % 1.0 < 0.01 for s, n, _ in self.starts)


def limit(passes):
    """(limit, target) in km/h from [(apex, off, seconds)], or None when speed does not explain the offs."""
    offs = sorted(a for a, o, _ in passes if o)
    clean = sorted(a for a, o, _ in passes if not o)
    if len(offs) < APEX_MIN_OFFS or len(clean) < APEX_MIN_CLEAN:
        return None
    best = None
    for cut in sorted(set(offs)):
        over_off = sum(1 for a in offs if a >= cut)
        over_clean = sum(1 for a in clean if a >= cut)
        score = over_off / len(offs) - over_clean / len(clean)
        if best is None or score > best[0]:
            best = (score, cut, over_off, over_clean)
    score, cut, over_off, over_clean = best
    if score < APEX_MIN_SCORE or over_off / (over_off + over_clean) < APEX_MIN_SHARE:
        return None
    under = sorted((s, a) for a, o, s in passes if not o and a < cut)
    if len(under) < 3:
        return None
    quick = [a for _, a in under[:max(3, len(under) // 3)]]   # the quickest third of the clean ones
    target = min(statistics.median(quick), cut - 1.0)
    return cut, target


class ApexCoach:
    """Keeps the passes per corner, the limits, and how the calls worked out."""

    def __init__(self, path):
        self.path = path
        self.passes = {}                 # corner -> [[apex, off, seconds], ...] oldest first
        self.limits = {}
        self.calls = {}                  # corner -> calls made this run
        self.good = {}                   # corner -> passes after a call that stayed under and clean
        self.last = {}                   # corner -> (over the limit or off) on the last pass
        self.missed = {}                 # corner -> calls in a row that didn't work
        self.rest = {}                   # corner -> passes still to stay quiet
        self.waiting = {}                # corner -> lap of the call not checked yet
        self.new = 0
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.passes = {k: [list(p) for p in v][-APEX_KEEP:] for k, v in data.get("passes", {}).items()}
        except Exception:
            pass
        for corner in self.passes:
            self._fit(corner)

    def _fit(self, corner):
        found = limit(self.passes.get(corner, []))
        if found is None:
            self.limits.pop(corner, None)
        else:
            self.limits[corner] = found

    def add(self, corner, apex, off, seconds):
        """A finished pass. Returns "good", "over", "slow" or None: how the call before it worked out."""
        known = self.limits.get(corner)
        over = off or (known is not None and apex >= known[0])
        self.last[corner] = over
        result = None
        self.rest[corner] = max(0, self.rest.get(corner, 0) - 1)
        if self.waiting.pop(corner, None) is not None:
            result = "over" if over else "good"
            if not over and known is not None and apex < known[1] - APEX_GOOD_KPH:
                result = "slow"                      # clean, but too slow to praise
            self.missed[corner] = self.missed.get(corner, 0) + 1 if over else 0
            if self.missed[corner] >= 3:
                self.missed[corner], self.rest[corner] = 0, 3
            if result == "good":
                self.good[corner] = self.good.get(corner, 0) + 1
        rows = self.passes.setdefault(corner, [])
        rows.append([round(apex, 1), bool(off), round(seconds, 3)])
        del rows[:-APEX_KEEP]
        self.new += 1
        self._fit(corner)
        return result

    def seed(self, found):
        """Older passes, from telemetry files: they go before the ones driven now."""
        old = {}
        for corner, _, apex, off, seconds in found:
            old.setdefault(corner, []).append([round(apex, 1), bool(off), round(seconds, 3)])
        for corner, rows in old.items():
            self.passes[corner] = (rows + self.passes.get(corner, []))[-APEX_KEEP:]
            self._fit(corner)
        self.new += len(found)
        return len(found)

    def wants_call(self, corner, first_lap):
        """Call it on the first flying lap of a run, and after a pass over the limit or off.
        After 3 calls in a row that didn't work it stays quiet for 3 passes."""
        if corner not in self.limits or self.rest.get(corner, 0) > 0:
            return False
        return first_lap or self.last.get(corner, False)

    def text(self, corner):
        return f"{corner}. Apex {self.limits[corner][1]:.0f}"

    def called(self, corner, lap):
        self.calls[corner] = self.calls.get(corner, 0) + 1
        self.waiting[corner] = lap

    def off_share(self, corner):
        rows = self.passes.get(corner, [])
        return sum(1 for r in rows if r[1]) / len(rows) if rows else 0.0

    def save(self, track):
        if not self.new:
            return
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_text(json.dumps({"track": track, "updated": datetime.now().strftime("%Y-%m-%d %H:%M"),
                                         "note": "apex km/h, wheels off on the exit, seconds to the next corner",
                                         "limits": {k: [round(x, 1) for x in v] for k, v in self.limits.items()},
                                         "passes": self.passes}, indent=1), encoding="utf-8")

    def report(self):
        """Lines for the summary."""
        out = []
        for corner, (cut, target) in sorted(self.limits.items(), key=lambda i: -self.off_share(i[0])):
            rows = self.passes[corner]
            over = [r for r in rows if r[0] >= cut]
            under = [r for r in rows if r[0] < cut]
            line = (f"{corner}: off on {sum(1 for r in over if r[1])} of {len(over)} passes at {cut:.0f} km/h or more, "
                    f"{sum(1 for r in under if r[1])} of {len(under)} below. Aim for {target:.0f}")
            if self.calls.get(corner):
                line += f". Called {self.calls[corner]} times, {self.good.get(corner, 0)} passes after it were clean and at the right speed"
            out.append(line)
        return out


def passes_from_ibt(path, reference, irsdk_module):
    """The same passes from a telemetry file: [(corner, lap, apex, off, seconds)]. Dry laps only."""
    ibt = irsdk_module.IBT()
    ibt.open(str(path))
    try:
        have = set(ibt.var_headers_names or [])

        def get(name, default=0):
            if name not in have:
                return None
            values = ibt.get_all(name)
            return [v[-1] if isinstance(v, (list, tuple)) else v for v in values]
        rows = [get(n) for n in ("SessionTime", "LapDistPct", "Speed", "PlayerTrackSurface", "Lap",
                                 "OnPitRoad", "PlayerCarMyIncidentCount", "WeatherDeclaredWet")]
    finally:
        try:
            ibt.close()
        except Exception:
            pass
    if any(r is None for r in rows[:7]):
        return []
    wet = rows[7] or [False] * len(rows[0])
    watch, out, stint, last_lap, last_inc = ApexWatch(reference), [], 0, None, None
    for t, pct, v, surface, lap, pit, inc, w in zip(*rows[:7], wet):
        if pit or w:
            watch.reset()
            stint, last_lap, last_inc = 0, lap, inc
            continue
        if last_lap is not None and lap > last_lap:
            stint += 1
        last_lap = lap
        gained = 0 if last_inc is None else inc - last_inc
        last_inc = inc
        done = watch.update(t, pct, v * 3.6, surface == 0, lap, gained)
        if done and stint >= 1:                            # no out laps: cold tyres
            out.append(done)
    return out
