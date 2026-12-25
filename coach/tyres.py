"""tyres: from coach_rev4.6.py (rev 5.0 split)."""
from .base import *  # noqa: F401,F403


class StintLog:
    """What happened since leaving the pits, for the pit summary on the overlay."""

    def __init__(self):
        self.start(None)

    def start(self, incidents):
        self.laps, self.corners, self.offs = [], {}, {}
        self.clean = []
        self.incidents0 = self.incidents = incidents

    def lap(self, seconds, clean=True):
        self.laps.append(seconds)
        if clean:
            self.clean.append(seconds)

    def corner(self, name, delta, short):
        self.corners.setdefault(name, []).append((delta, short))

    def off(self, corner, part):
        key = f"{corner} {part}"
        self.offs[key] = self.offs.get(key, 0) + 1

    def fix(self):
        """(corner, average loss a lap, most frequent cause) for the corner that cost the most."""
        best = None
        for name, rows in self.corners.items():
            if len(rows) < 2:
                continue
            loss = sum(max(0.0, d) for d, _ in rows)
            avg = loss / len(rows)
            if avg >= 0.05 and (best is None or loss > best[0]):
                causes = [c for d, c in rows if c and d > 0.05]
                cause = max(set(causes), key=causes.count) if causes else None
                best = (loss, name, avg, cause)
        return None if best is None else best[1:]

    def summary(self, reference_time=None):
        best = min(self.clean or self.laps) if self.laps else None      # clean laps first (rev 5.3)
        inc = None if self.incidents0 is None or self.incidents is None else self.incidents - self.incidents0
        return dict(laps=len(self.laps), best=best, last=self.laps[-1] if self.laps else None,
                    best_vs=(best - reference_time) if (best is not None and reference_time) else None,
                    fix=self.fix(), incidents=inc,
                    offs=sorted(self.offs.items(), key=lambda i: -i[1]))


class TyreMonitor:
    """Live read of the tyres: how hard they are being worked (slide time) and whether grip is
    falling (apex speeds against the early laps on the same set). iRacing only reports wear and
    carcass temperatures in the pit stall, so nothing here is a measured wear figure."""

    def __init__(self, reference=None, track_length_m=None):
        self.corners = [(s["name"], s["start_pct"], s["end_pct"])
                        for s in (reference or {}).get("segments", []) if s.get("kind") == "corner"]
        self.length_km = (track_length_m or (reference or {}).get("track_length_m") or 5000.0) / 1000.0
        self.new_set()

    def new_set(self):
        self.laps = []           # per lap on this set: dict(age, mins, slide, clean)
        self.age = 0             # laps on this set, counting the out lap
        self.last_call_age = None
        self.going_off_streak = 0
        self.wear_log = []
        self._start_lap()

    def _start_lap(self):
        self.mins, self.slide, self.clean, self.pit = {}, 0.0, True, False

    def tick(self, pct, kph, yaw, steer, on_pit_road, dt=1.0 / 60):
        if on_pit_road:
            self.pit = True
            return
        if kph > 30 and abs(yaw) > 0.15 and abs(steer) > 0.05 and yaw * steer < 0:
            self.slide += dt
        for name, a, b in self.corners:
            if (a <= pct <= b) if a <= b else (pct >= a or pct <= b):
                if kph > 20 and (name not in self.mins or kph < self.mins[name]):
                    self.mins[name] = kph
                break

    def spoil(self):
        self.clean = False

    def line(self):
        """End of a lap on track."""
        self.age += 1
        if not self.pit:
            self.laps.append(dict(age=self.age, mins=self.mins, slide=self.slide, clean=self.clean))
            self.laps = self.laps[-40:]
        self._start_lap()

    def log_wear(self, lap, values):
        if values and all(v is not None for v in values):
            self.wear_log.append((lap, self.age, values))

    # ---------------------------------------------------------------- reading
    def _baseline(self):
        lo, hi = TYRE_BASE_LAPS
        laps = [l for l in self.laps if lo <= l["age"] <= hi and l["clean"]
                and len(l["mins"]) == len(self.corners)]
        if len(laps) < 3:
            return None, None
        base = {name: statistics.median(l["mins"][name] for l in laps) for name, _, _ in self.corners}
        return base, statistics.median(l["slide"] for l in laps)

    def read(self):
        """(state, spoken text, panel text, log line)."""
        recent = [l for l in self.laps if l["age"] >= 2][-3:]
        self.numbers = dict(age=self.age, slide=None, ratio=None, grip=None)
        if len(recent) < 2:
            return ("wait", "Tyres: not enough laps yet", "TYRES\nnot enough laps", "not enough laps")
        slide = statistics.median(l["slide"] for l in recent)
        slide_km = slide / self.length_km
        base, base_slide = self._baseline()
        grip, down = None, []
        if base and self.corners:
            clean = [l for l in self.laps if l["age"] > TYRE_BASE_LAPS[1] and l["clean"]
                     and len(l["mins"]) == len(self.corners)][-3:]
            if len(clean) >= 2:
                per_corner = {name: statistics.median(l["mins"][name] for l in clean) - base[name]
                              for name, _, _ in self.corners}
                grip = statistics.median(per_corner.values())
                down = [name for name, d in per_corner.items() if d <= -TYRE_GOING_OFF_KPH]
        ratio = slide / base_slide if base_slide and base_slide > 0.05 else None
        self.numbers = dict(age=self.age, slide=slide, ratio=ratio, grip=grip)
        log = (f"age {self.age} laps, slide {slide:.2f} s/lap ({slide_km:.3f} s/km)"
               + (f", x{ratio:.1f} early laps" if ratio else "")
               + (f", grip {grip:+.1f} kph" if grip is not None else ""))
        if grip is not None and grip <= -TYRE_GOING_OFF_KPH and self.age >= TYRE_MIN_AGE \
                and len(down) >= 3:
            return ("going_off",
                    f"Tyres going off. Down {-grip:.0f} in {len(down)} corners. "
                    f"Brake earlier, easy on the exits",
                    "TYRES GOING OFF\nBRAKE EARLIER", log)
        if getattr(self, "wet", False):                  # wet: sliding is the conditions, not tyre abuse
            return ("ok", f"Tyres: wet, {self.age} laps on this set, sliding {slide:.1f} seconds a lap",
                    "TYRES: WET", log + ", wet")
        if slide_km >= PUSH_SLIDE_S_PER_KM and (ratio is None or ratio >= 1.5 or self.age <= TYRE_BASE_LAPS[1]):
            extra = f", {ratio:.1f} times your early laps" if ratio and ratio >= 1.5 else ""
            return ("pushing", f"Tyres: pushing hard, sliding {slide:.1f} seconds a lap{extra}",
                    "TYRES: PUSHING HARD\nSLIDING", log)
        if grip is not None:
            text = f"Tyres: grip steady after {self.age} laps, sliding {slide:.1f} seconds a lap"
        else:
            text = f"Tyres: {self.age} laps on this set, sliding {slide:.1f} seconds a lap"
        return ("ok", text, "TYRES OK", log)

    def call(self):
        """A tyre call for the line, or None. Needs the state twice in a row before speaking."""
        state, text, panel, log = self.read()
        if state not in ("going_off", "pushing"):
            self.going_off_streak = 0
            return None
        self.going_off_streak += 1
        if self.going_off_streak < 2:
            return None
        if self.last_call_age is not None and self.age - self.last_call_age < TYRE_CALL_LAPS:
            return None
        self.last_call_age = self.age
        return state, text, panel, log
