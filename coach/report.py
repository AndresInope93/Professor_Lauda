"""report: what this run says about your driving, short enough to read in the garage (rev 6.0).

  - Progress: best clean lap, usual lap and consistency against your earlier runs at this track.
  - Corners: which ones got faster or slower than last time.
  - One thing to fix next, with the chain that explains it: "Braked late, slow at the apex, slow
    onto the straight".
Only like is compared with like: clean laps, dry with dry, wet with wet. The history is kept in
cars\\<car>_<track>_history.json, the last 40 runs.
"""
from .base import *  # noqa: F401,F403
from .textfmt import display_lap_time

HISTORY_KEEP = 40
MIN_LAPS = 3              # clean laps in a run before it is kept and compared
MIN_PASSES = 3            # passes of a corner before it is judged
CORNER_MOVE_S = 0.05      # a corner changed when its middle time moved this much


class SessionReport:
    def __init__(self, path=None):
        self.path = path
        self.kind = "Practice"   # "Race" or "Practice" (qualifying and tests count as practice)
        self.history = []
        if path is not None:
            try:
                self.history = json.loads(path.read_text(encoding="utf-8")).get("runs", [])
            except Exception:
                self.history = []
        self.corners = {}        # name -> [dict(lap, seconds, delta, early, slower, late)]
        self.after = {}          # name -> {lap: delta} of the straight after it
        self.offs = {}           # name -> set of laps run wide on the exit
        self.apex = {}           # name -> [(apex km/h, ran wide)] of every dry pass

    # ---------------------------------------------------------------- collecting
    def add(self, lap, name, seconds, delta, measured=None):
        if name.startswith("After "):
            self.after.setdefault(name[6:], {})[lap] = delta
            return
        m = measured or {}
        self.corners.setdefault(name, []).append(dict(
            lap=lap, seconds=seconds, delta=delta, early=m.get("brake_early_m"),
            slower=m.get("apex_slower_kph"), late=m.get("throttle_late_m"), coast=m.get("coast_extra_s")))

    def off(self, lap, name):
        self.offs.setdefault(name, set()).add(lap)

    def passed(self, lap, name, kph, wide):
        """One pass through a corner, from the apex watch: its slowest speed and how the exit went."""
        self.apex.setdefault(name, []).append((kph, bool(wide)))
        if wide:
            self.off(lap, name)

    # ---------------------------------------------------------------- reading
    def chain(self, name):
        """What leads to what at this corner: ["braked late", "slow at the apex", ...]."""
        rows = self.corners.get(name, [])
        wide = len(self.offs.get(name, ()))
        mid = lambda rs, key: statistics.median([r[key] for r in rs if r.get(key) is not None]) \
            if any(r.get(key) is not None for r in rs) else None
        if wide >= 2 and wide >= 0.25 * max(len(rows), len(self.apex.get(name, ()))):
            fast = [v for v, w in self.apex.get(name, ()) if w]
            kept = [v for v, w in self.apex.get(name, ()) if not w]
            if len(fast) >= 2 and len(kept) >= 2 and statistics.median(fast) - statistics.median(kept) >= 2.0:
                return [f"{statistics.median(fast):.0f} km/h at the apex ({statistics.median(kept):.0f} when clean)",
                        f"ran wide on the exit {wide} times"]
            return [f"ran wide on the exit {wide} times"]
        losing = [r for r in rows if r["delta"] > 0.05]
        if len(losing) < 2:
            return []
        out = []
        early, slower, late, coast = (mid(losing, k) for k in ("early", "slower", "late", "coast"))
        if early is not None and early <= -CAUSE_BRAKE_M:
            out.append("braked late")
        elif early is not None and early >= CAUSE_BRAKE_M:
            out.append("braked early")
        if coast is not None and coast >= CAUSE_COAST_S:
            out.append("coasting")
        if slower is not None and slower >= CAUSE_APEX_KPH:
            out.append(f"{slower:.0f} km/h slow at the apex")
        if late is not None and late >= CAUSE_THROTTLE_M:
            out.append("late on the throttle")
        after = self.after.get(name, {})
        lost = [after[r["lap"]] for r in losing if r["lap"] in after]
        if out and lost and statistics.median(lost) >= 0.03:
            out.append("slow on the next straight")
        return out

    def fix(self):
        """(corner, seconds a lap, chain) for the corner that costs the most, straight after included;
        a corner run wide on a third of the laps comes first: it costs incidents."""
        best = None
        for name, rows in self.corners.items():
            off = len(self.offs.get(name, ()))
            if len(rows) + off < MIN_PASSES:
                continue
            after = self.after.get(name, {})
            loss = [max(0.0, r["delta"]) + max(0.0, after.get(r["lap"], 0.0)) for r in rows]
            avg = sum(loss) / len(loss)
            wide = off >= 3 and off >= max(len(rows), len(self.apex.get(name, ()))) / 3
            key = (wide, off if wide else avg, avg)
            if (wide or avg >= 0.05) and (best is None or key > best[0]):
                best = (key, name, avg)
        return None if best is None else (best[1], best[2], self.chain(best[1]))

    def run_data(self, laps, not_clean, wet, incidents):
        """This run as one history row, or None when it is too short. laps: [(session, number, s)]."""
        clean = [t for label, n, t in laps if (label, n) not in not_clean]
        if len(clean) < MIN_LAPS:
            return None
        best = min(clean)
        usual = [t for t in clean if t <= best * 1.03]            # not the laps in traffic or cool-down
        corners = {name: round(statistics.median(r["seconds"] for r in rows), 3)
                   for name, rows in self.corners.items() if len(rows) >= MIN_PASSES}
        return dict(date=datetime.now().strftime("%Y-%m-%d %H:%M"), wet=bool(wet), laps=len(laps), clean=len(clean),
                    best=round(best, 3), usual=round(statistics.median(usual), 3),
                    spread=round(statistics.pstdev(usual), 3) if len(usual) >= 3 else None,
                    offs=sum(len(v) for v in self.offs.values()), incidents=incidents, corners=corners)

    def lines(self, now):
        """The report as short lines."""
        out = []
        if now is None:
            out.append(f"Too short to compare: {MIN_LAPS} clean laps are needed")
            before = []
        else:
            before = [r for r in self.history if bool(r.get("wet")) == now["wet"] and r.get("best")]
            line = f"Best clean {display_lap_time(now['best'])}, usual {display_lap_time(now['usual'])}"
            if now["spread"] is not None:
                line += f", spread {now['spread']:.2f} s"
            out.append(line + f". Clean laps {now['clean']} of {now['laps']}")
        if before:
            top = min(before, key=lambda r: r["best"])
            same = [r for r in before if r.get("kind") == self.kind]
            last = same[-1] if same else None
            gap = now["best"] - top["best"]
            out.append(f"Against your best here ({display_lap_time(top['best'])}, {top['date'][:10]}): "
                       + ("new best by " + f"{-gap:.3f} s" if gap < 0 else f"{gap:+.3f} s"))
        if before and last is None:
            out.append(f"First {self.kind.lower()} kept here: the next one is compared with it")
        elif before:
            parts = [f"usual lap {now['usual'] - last['usual']:+.2f} s"]
            if now["spread"] is not None and last.get("spread") is not None:
                parts.append(f"spread {now['spread'] - last['spread']:+.2f} s")
            rate = lambda r: 10.0 * r.get("offs", 0) / max(1, r["laps"])
            parts.append(f"wide exits per 10 laps {rate(now):.1f} (was {rate(last):.1f})")
            out.append(f"Against the last run ({last['date'][:10]}): " + ", ".join(parts))
            moved = sorted((now["corners"][c] - last["corners"][c], c) for c in now["corners"]
                           if c in last.get("corners", {}))
            better = [f"{c} {d:+.2f}" for d, c in moved if d <= -CORNER_MOVE_S][:3]
            worse = [f"{c} {d:+.2f}" for d, c in reversed(moved) if d >= CORNER_MOVE_S][:3]
            if better:
                out.append("Faster now: " + ", ".join(better))
            if worse:
                out.append("Slower now: " + ", ".join(worse))
        elif now is not None:
            out.append("First run kept at this track: next time you see the progress here")
        found = self.fix()
        if found is None:
            out.append("Fix next: nothing stands out")
        else:
            name, loss, chain = found
            why = " -> ".join(chain)
            out.append(f"Fix next: {name}" + (f" ({loss:.2f} s a lap)" if loss >= 0.05 else "")
                       + (f". {why[0].upper() + why[1:]}" if why else ""))
        return out

    def save(self, now):
        if self.path is None or now is None:
            return
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_text(json.dumps({"runs": (self.history + [now])[-HISTORY_KEEP:]}, indent=1),
                             encoding="utf-8")
