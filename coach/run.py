"""run: from coach_rev4.6.py (rev 5.0 split)."""
from .base import *  # noqa: F401,F403
from .events import EVENTS
from .textfmt import display_lap_time


class SessionNotes(list):
    """Notes that carry the session they were written in, once there has been more than one."""

    def __init__(self, run):
        super().__init__()
        self.run = run

    def append(self, text):
        label = self.run.session
        EVENTS.emit("note", text=text, session=label)
        super().append(f"[{label}] {text}" if label else text)


class Run:
    """Everything measured while the agent is running."""

    def __init__(self, log_dir):
        stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        log_dir.mkdir(parents=True, exist_ok=True)
        self.csv_path = log_dir / f"coach_{stamp}_corners.csv"
        self.summary_path = log_dir / f"coach_{stamp}_summary.txt"
        self.events_path = log_dir / f"coach_{stamp}_events.jsonl"
        EVENTS.open(self.events_path)
        EVENTS.emit("start", version=REVISION)
        self._file = open(self.csv_path, "w", newline="")
        self._csv = csv.writer(self._file)
        self._csv.writerow(["lap", "corner", "seconds", "reference", "delta", "entry", "exit", "spoken",
                            "cause", "brake_early_m", "apex_slower_kph", "coast_extra_s", "throttle_late_m",
                            "release_extra_kph", "release_late_m", "session"])
        self.track = self.car = "unknown"
        self.car_info = ""
        self.reference = None
        self.ref_modes = []            # reference in use, in order: "file" or "session"
        self.laps = []                 # (session, lap number, seconds)
        self.not_clean = {}            # (session, lap number) -> "wheels off", "contact", ... (rev 5.3)
        self.report = []               # (session, [lines]): the short report on top of the summary (rev 6.0)
        self.session = ""              # label of the session running now: "Practice", "Race", ...
        self.sessions = []             # labels in the order they ran
        self.corners = {}              # name -> [delta, ...]
        self.notes = SessionNotes(self)  # brake bias checks and other one-off results
        self.offs = {}                 # corner name -> number of offs or incidents there
        self.causes = {}               # corner name -> {cause: how often it explained a loss}
        self.fps_sum = 0.0
        self.fps_count = 0
        self.fps_min = None
        self.started = time.time()
        self.cpu_started = time.process_time()

    def start_session(self, kind, number):
        """A new iRacing session (practice, qualify, race...): laps and notes are grouped by it."""
        label = kind or f"Session {number}"
        if label in self.sessions:
            label = f"{label} {number}"
        self.session = label
        self.sessions.append(label)
        EVENTS.emit("session", session=label, number=number)
        return label

    def _row(self, values):
        self._csv.writerow(values + [""] * (15 - len(values)) + [self.session])

    def add_corner(self, lap, name, seconds, delta, entry=None, exit_=None, cause=None, measured=None):
        EVENTS.emit("corner", lap=lap, corner=name, seconds=seconds, delta=delta, entry=entry, exit=exit_,
                    cause=cause)
        self.corners.setdefault(name, []).append(delta)
        if cause:
            kind = cause.split(" ")[0] if not cause[0].isdigit() else "Slow"
            kind = {"Braked": "braking", "Lifted": "lifting", "Coasting": "coasting",
                    "Throttle": "late throttle", "Slow": "slow apex",
                    "Over-braked": "over-braked"}.get(kind, kind)
            if "apex" in cause:
                kind = "slow apex"
            if cause.startswith("Second brake"):
                kind = "second brake"
            elif cause.startswith("Soft first hit"):
                kind = "soft first hit"
            elif cause.startswith("Running wide"):
                kind = "running wide on throttle"
            elif cause.startswith("Lifted on the exit"):
                kind = "lift on exit"
            self.causes.setdefault(name, {}).setdefault(kind, 0)
            self.causes[name][kind] += 1
        part = lambda value: "" if value is None else f"{value:+.3f}"
        m = measured or {}
        num = lambda key: "" if key not in m else f"{m[key]:+.2f}"
        self._row([lap, name, f"{seconds:.3f}", f"{seconds - delta:.3f}", f"{delta:+.3f}",
                            part(entry), part(exit_), "", cause or "", num("brake_early_m"),
                            num("apex_slower_kph"), num("coast_extra_s"), num("throttle_late_m"),
                            num("release_extra_kph"), num("release_late_m")])

    def add_off(self, lap, name, seconds, reason):
        self.offs[name] = self.offs.get(name, 0) + 1
        EVENTS.emit("off", lap=lap, corner=name, seconds=seconds, reason=reason)
        self._row([lap, name, f"{seconds:.3f}", "", "", "", "", reason])

    def add_cue(self, lap, text):
        EVENTS.emit("cue", lap=lap, text=text)
        self._row([lap, text, "", "", "", "", "", "yes"])

    def add_fps(self, fps):
        self.fps_sum += fps
        self.fps_count += 1
        if self.fps_min is None or fps < self.fps_min:
            self.fps_min = fps

    def close(self):
        self._file.close()
        EVENTS.emit("end", laps=len(self.laps), car=self.car, track=self.track, counts=dict(EVENTS.counts))
        EVENTS.close()
        wall = time.time() - self.started
        cpu = time.process_time() - self.cpu_started
        lines = [f"iRacing Coach rev {REVISION} - session summary"
                 + (" (replay of " + ", ".join(REPLAY) + ")" if REPLAY else ""),
                 f"Date: {datetime.now():%Y-%m-%d %H:%M}",
                 f"Track: {self.track}",
                 f"Car: {self.car}" + (f" ({self.car_info})" if self.car_info else "")]
        if self.reference:
            lines.append(f"Lap on file: {display_lap_time(self.reference['lap_time'])} "
                         f"({self.reference['source']})")
            names = {"file": "the lap on file", "ideal": "best of each corner", "pro": "pro lap",
                     "session": "session best", "damp": "session best (damp track)"}
            used, switches = [], 0
            for k, mode in enumerate(self.ref_modes):
                if k and mode != self.ref_modes[k - 1]:
                    switches += 1
                if mode not in used:
                    used.append(mode)
            if used:
                lines.append("Reference in use: " + ", ".join(names[m] for m in used)
                             + (f"  (switched {'once' if switches == 1 else f'{switches} times'})"
                                if switches else ""))
        else:
            lines.append("Reference lap: none found, lap times only")
        lines += [f"Agent running: {wall / 60:.1f} min", ""]
        for label, found in self.report:
            lines.append(f"REPORT, {label}")
            lines += [f"  - {line}" for line in found] + [""]
        if self.laps:
            why = lambda label, number: self.not_clean.get((label, number))
            clean = [t for l, n, t in self.laps if not why(l, n)]
            best = min(clean) if clean else None
            fastest = min(self.laps, key=lambda row: row[2])
            lines.append(f"Laps timed: {len(self.laps)}   clean: {len(clean)}   best clean: "
                         + (display_lap_time(best) if clean else "none"))
            if best is None or fastest[2] < best:
                lines.append(f"Fastest of any: {display_lap_time(fastest[2])} on lap {fastest[1]}, not clean "
                             f"({why(fastest[0], fastest[1])})")
            shown = None
            for label, number, seconds in self.laps:
                if label != shown and (label or shown):
                    shown = label
                    in_session = [t for l, _, t in self.laps if l == label]
                    good = [t for l, n, t in self.laps if l == label and not why(l, n)]
                    lines.append(f" {label or 'Session'}: {len(in_session)} lap{'' if len(in_session) == 1 else 's'}, best clean "
                                 + (display_lap_time(min(good)) if good else "none"))
                gap = ""
                if self.reference:
                    gap = f"  ({seconds - self.reference['lap_time']:+.3f} vs lap on file)"
                lines.append(f"  lap {number:>3}: {display_lap_time(seconds)}{gap}"
                             f"{'  <- best' if seconds == best else ''}"
                             + (f"  ({why(label, number)})" if why(label, number) else ""))
        else:
            lines.append("Laps timed: 0")
        lines.append("")
        if self.corners:
            lines.append("Per corner, seconds vs the reference in use at the time (plus = slower):")
            lines.append(f"  {'corner':<16}{'times':>6}{'average':>9}{'best':>8}{'worst':>8}")
            order = [s["name"] for s in self.reference["segments"]]
            for name in order:
                d = self.corners.get(name)
                if d:
                    lines.append(f"  {name:<16}{len(d):>6}{sum(d) / len(d):>+9.3f}{min(d):>+8.3f}{max(d):>+8.3f}")
            ranked = sorted(((sum(d) / len(d), n) for n, d in self.corners.items()), reverse=True)
            losers = [f"{n} ({avg:+.2f} s)" for avg, n in ranked[:2] if avg > 0]
            if losers:
                lines.append("")
                lines.append("Biggest average losses: " + ", ".join(losers))
            lines.append("")
        if self.causes:
            lines.append("What the losses came from (times each cause was the biggest):")
            for name, kinds in self.causes.items():
                ranked = sorted(kinds.items(), key=lambda item: -item[1])
                lines.append(f"  {name:<22}" + ", ".join(f"{kind} x{count}" for kind, count in ranked))
            lines.append("")
        if self.offs:
            lines.append("Off-tracks and incidents (not timed, no cue): "
                         + ", ".join(f"{name} x{count}" for name, count in self.offs.items()))
            lines.append("")
        if self.notes:
            lines += self.notes + [""]
        if self.fps_count:
            lines.append(f"FPS on track: average {self.fps_sum / self.fps_count:.1f}, "
                         f"minimum {self.fps_min:.1f}")
        if wall > 0:
            lines.append(f"Agent CPU use: {cpu / wall * 100:.2f}% of one core")
        text = "\n".join(lines)
        self.summary_path.write_text(text + "\n", encoding="utf-8")
        return text
