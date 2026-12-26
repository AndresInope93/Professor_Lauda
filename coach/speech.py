"""speech: every spoken line except key-press answers goes through one arbiter (rev 5.0).

Kinds, most urgent first:
  safety    car ahead into a braking zone, no brake in a slide
  incident  reset after an early incident, lap-one start call
  warning   the straight before a problem corner, lock-up reminders, track limits
  info      fuel, tyres, reference and track-state notices, personal best
  coach     corner cues and the lap focus
  lap       the lap time
Rules (numbers in base.py, SPEECH_*):
  - When several lines are due, the most urgent goes first.
  - One line at a time: the next waits until the voice is free, so an urgent line
    never sits behind a queue of cues.
  - While braking hard at speed, coach, info and lap lines wait (warnings and
    safety don't).
  - A coach line that could not be said within SPEECH_STALE_S is dropped: it is
    about a corner already gone. A lap time waits SPEECH_STALE_LAP_S, others
    SPEECH_STALE_INFO_S.
  - The same line is not said twice within SPEECH_REPEAT_S.
  - Optional limit of coach lines per lap ("coach_cues_per_lap" in settings.json,
    0 = no limit). Everything said, held or dropped goes to the event log.
"""
from .base import *  # noqa: F401,F403
from .events import EVENTS

PRIORITY = {"safety": 0, "incident": 1, "warning": 2, "info": 3, "coach": 4, "lap": 5}
HOLD_IN_BRAKING = {"info", "coach", "lap"}


def likely_lines(reference, apexes=None):
    """The lines this track will probably need, for the voice to make in the garage (rev 5.3):
    the apex calls and warnings first, then the lap focus with its usual causes."""
    corners = [s["name"] for s in (reference or {}).get("segments", []) if s.get("kind") == "corner"]
    out = [apexes.text(w) for w in apexes.limits] if apexes is not None else []
    out += ["No focus. Every corner within a tenth", "Session best. Next lap at 95 percent",
            "Personal best. Next lap at 95 percent", "Reference: session best. No lap yet.",
            "No stop needed. Tyres good. Push", "Tyres good. Push", "Three laps left. Tyres good. Push",
            "Rear tyres sliding. Easier on the exits", "Tyres going off. Brake earlier, easy on the exits",
            "Front left working hard. Slower in, less steering", "Front right working hard. Slower in, less steering",
            "Rear left working hard. Easier on the exits", "Rear right working hard. Easier on the exits"]
    for w in corners:
        out += [f"{w} exit. Wait for the wheel", f"{w}. Brake a touch earlier",
                f"{w}, running wide on the throttle. Less entry speed"]
    causes = ("Coasting", "Slow apex", "Lift on the exit", "Running wide on throttle", "Braked late", "Braked early")
    for tenth in range(1, 6):                            # small losses are the common ones
        for w in corners:
            out.append(f"Focus {w}, plus 0.{tenth}")
            out += [f"Focus {w}. {cause}, plus 0.{tenth}" for cause in causes]
    return out


def kind_of(text):
    """The kind of a line queued without one (the rev 4 call sites)."""
    if text in (TRAFFIC_TEXT, SLIDE_TEXT):
        return "safety"
    if text.startswith(("Reset.", "Lap one.")):
        return "incident"
    if text.endswith(("Wait for the wheel", "Brake a touch earlier")) or " locks" in text \
            or "Rear locks" in text or "off the track" in text.lower() or "running wide" in text:
        return "warning"
    if text.startswith(("Fuel", "Pit", "Tyres", "Track", "Damp", "Reference", "No reference", "No wet",
                        "Agent ready", "Personal best", "Session best", "No ")):
        return "info"
    return "coach"


class SpeechArbiter:
    def __init__(self, speak, speaking, per_lap=0):
        self._speak = speak            # speak(text): voice and overlay
        self._speaking = speaking      # True while a line is playing
        self.per_lap = per_lap or 0
        self.items = []                # [due time, order, kind, text, queued at]
        self._order = 0
        self.said = {}                 # text -> time last said
        self.lap_counts = {}           # lap -> coach lines said
        self.dropped = 0
        self.held = 0

    # rev 4 call sites: to_say.append((due, text))
    def append(self, item):
        due, text = item
        self.add(text, kind_of(text), due)

    def add(self, text, kind="coach", due=0.0):
        self._order += 1
        self.items.append([due, self._order, kind, text, time.perf_counter()])

    def clear(self):
        for item in self.items:
            EVENTS.emit("speech_drop", text=item[3], speech_kind=item[2], why="cleared")
        self.items = []

    def __len__(self):
        return len(self.items)

    def __bool__(self):
        return bool(self.items)

    def pump(self, now, braking=False, lap=None):
        if not self.items:
            return
        due = [i for i in self.items if i[0] <= now]
        if not due:
            return
        for item in list(due):                         # drop what is too old or a repeat
            waited = now - max(item[0], item[4])
            limit = {"coach": SPEECH_STALE_S, "lap": SPEECH_STALE_LAP_S}.get(item[2], SPEECH_STALE_INFO_S)
            repeat = now - self.said.get(item[3], -1e9) < SPEECH_REPEAT_S
            if waited > limit or repeat:
                self.items.remove(item)
                due.remove(item)
                self.dropped += 1
                EVENTS.emit("speech_drop", text=item[3], speech_kind=item[2],
                            why="repeat" if repeat else f"waited {waited:.1f} s")
        if not due or self._speaking():
            return
        due.sort(key=lambda i: (PRIORITY.get(i[2], 4), i[1]))
        for item in due:
            if braking and item[2] in HOLD_IN_BRAKING:
                self.held += 1
                continue
            if item[2] == "coach" and self.per_lap and lap is not None \
                    and self.lap_counts.get(lap, 0) >= self.per_lap:
                self.items.remove(item)
                self.dropped += 1
                EVENTS.emit("speech_drop", text=item[3], speech_kind="coach", why="lap limit")
                continue
            self.items.remove(item)
            if item[2] == "coach" and lap is not None:
                self.lap_counts[lap] = self.lap_counts.get(lap, 0) + 1
            self.said[item[3]] = now
            EVENTS.emit("say", text=item[3], speech_kind=item[2], lap=lap,
                        waited=round(now - max(item[0], item[4]), 2))
            self._speak(item[3])
            if self._speaking():                       # a real voice: one line at a time
                return
