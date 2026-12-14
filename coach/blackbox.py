"""blackbox: from coach_rev4.6.py (rev 5.0 split)."""
from .base import *  # noqa: F401,F403
from .textfmt import signed_gap


class Blackbox:
    """Keeps the last 30 seconds of driving, so a key press can explain the
    latest mistake: a slide, a spin or an off, with the most likely cause."""

    def __init__(self):
        self.samples = deque(maxlen=int(WWW_BUFFER_S * WWW_HZ))

    def clear(self):
        self.samples.clear()

    def update(self, t, pct, speed, brake, throttle, steer, yaw, gear, surface, incidents, cold):
        self.samples.append((t, pct, speed, brake, throttle, steer, yaw, gear, surface, incidents, cold))

    # ---------------------------------------------------------------- analysis
    @staticmethod
    def _events(buf):
        T, P, V, B, TH, ST, Y, G, SF, INC = range(10)
        events, run_cs, run_off = [], 0, 0
        for i, s in enumerate(buf):
            slide = s[V] > 8 and abs(s[Y]) > SLIDE_YAW and abs(s[ST]) > 0.05 and s[Y] * s[ST] < 0
            run_cs = run_cs + 1 if slide else 0
            if run_cs == int(SLIDE_MIN_S * WWW_HZ):
                events.append(("slide", i - run_cs + 1))
            off = s[SF] == 0 and s[V] > 3
            run_off = run_off + 1 if off else 0
            if run_off == max(1, int(OFF_MIN_S * WWW_HZ)):
                events.append(("off", i - run_off + 1))
            if i and s[INC] is not None and buf[i - 1][INC] is not None and s[INC] > buf[i - 1][INC]:
                gained = s[INC] - buf[i - 1][INC]
                events.append(({1: "off", 2: "loss", 4: "contact"}.get(gained, "loss"), i))
            if s[V] > 8 and abs(s[Y]) > SPIN_YAW and not any(
                    kind == "spin" and i - at <= WWW_HZ for kind, at in events[-3:]):
                events.append(("spin", i))
        return events

    def explain(self, reference=None):
        """(spoken text, panel text, log line) for the latest mistake, or None."""
        buf = list(self.samples)
        events = self._events(buf)
        if not events:
            return None
        clusters = [[events[0]]]
        for event in events[1:]:
            if buf[event[1]][0] - buf[clusters[-1][-1][1]][0] <= CLUSTER_S:
                clusters[-1].append(event)
            else:
                clusters.append([event])
        # the latest real mistake (off, spin, incident) wins over a small slide after it
        serious = [c for c in clusters if {kind for kind, _ in c} - {"slide"}]
        cluster = (serious or clusters)[-1]
        kinds = {kind for kind, _ in cluster}
        first, i0 = cluster[0]
        t0, pct0, v0, b0, th0, st0, y0, g0, _, _, cold = buf[i0]
        back = lambda seconds: max(0, i0 - int(seconds * WWW_HZ))
        where = self._where(reference, pct0)
        exiting = th0 > 0.3 and b0 < 0.05
        if where.startswith("After ") and exiting:          # just past a corner: call it its exit
            where = f"{where[6:]} exit"
        if "contact" in kinds:
            return (f"{where}. Contact.", "CONTACT", f"{where}: contact")
        phase = "braking" if b0 > 0.05 else "throttle" if th0 > 0.3 else "mid-corner"
        if "spin" in kinds and first != "off":
            what = "Spin"
        elif first == "off":
            what = "Off track"
        elif first == "loss":
            what = "Lost control"
        else:
            what = "Rear stepped out"
        if what == "Off track" and not where.endswith(" exit"):
            what += " on the exit" if th0 > 0.5 else " on entry" if b0 > 0.05 else ""
        else:
            what += {"braking": " under braking", "throttle": " on the throttle",
                     "mid-corner": " mid-corner"}[phase]
        causes = []
        # a downshift just before the rear let go (gear 0 is the moment of the shift)
        shifts, last = [], None
        for j in range(back(2.0), i0 + 1):
            gear = buf[j][7]
            if gear and gear > 0:
                if last is not None and gear < last and j >= back(0.7):
                    shifts.append(j)
                last = gear
        if what.startswith(("Rear", "Spin", "Lost")) and phase != "throttle" and shifts:
            causes.append("downshifted too early")
        if phase == "braking" and reference is not None:
            j = i0
            while j > 0 and buf[j - 1][3] >= 0.1:
                j -= 1
            late = self._brake_late_m(reference, buf[j][1])
            if late is not None and late >= CAUSE_BRAKE_M:
                causes.append(f"braked {late:.0f} meters late")
        if phase == "braking" and b0 >= 0.3 and abs(st0) > 0.25 and not shifts:
            causes.append("too much brake while turning")
        if phase == "throttle" and not what.startswith("Off"):
            rise = th0 - min(s[4] for s in buf[back(0.5):i0 + 1])
            early = None if reference is None else self._throttle_early_m(reference, buf[back(4.0):i0 + 1])
            ref_th = None if reference is None else self._ref(reference, "throttle", pct0)
            if rise >= 0.5:
                causes.append("throttle too fast")
            if early is not None and early >= CAUSE_BRAKE_M:
                causes.append(f"full throttle {early:.0f} meters earlier than the reference")
            elif ref_th is not None and th0 - ref_th >= 0.2:
                causes.append(f"{(th0 - ref_th) * 100:.0f} percent more throttle than the reference")
            if g0 and 0 < g0 <= 2 and not causes:
                causes.append(f"wheelspin in gear {g0}")
        if phase == "mid-corner":
            if max(s[4] for s in buf[back(0.8):i0 + 1]) > 0.6 and th0 < 0.2:
                causes.append("lifted mid-corner")
        if reference is not None:
            ref_speed = self._ref(reference, "speed", pct0)
            dv = None if ref_speed is None else v0 * 3.6 - ref_speed
            if what.startswith("Off") and b0 < 0.05:
                lifted = max(s[4] for s in buf[back(1.0):i0 + 1]) > 0.6 and \
                    min(s[4] for s in buf[back(1.0):i0 + 1]) < 0.2
                early = self._throttle_early_m(reference, buf[back(4.0):i0 + 1])
                if early is not None and early >= CAUSE_BRAKE_M:
                    causes.append(f"full throttle {early:.0f} meters earlier than the reference")
                elif dv is not None and -15 < dv <= -3 and not lifted:
                    causes.append(f"{-dv:.0f} slower than the reference, so the line, not the speed")
                if lifted:
                    causes.append("lifted while running wide")
            elif not what.startswith("Off") and dv is not None and dv >= 5:
                causes.append(f"{dv:.0f} faster than the reference")
        if cold:
            causes.append("cold tyres")
        spoken = f"{where}. {what}." + (f" {causes[0][0].upper()}{causes[0][1:]}" if causes else "") \
            + "".join(f", {c}" for c in causes[1:]) + ("." if causes else "")
        panel = what.upper() + (f"\n{causes[0].upper()}" if causes else "")
        log = f"{where}: {what.lower()}" + (f" - {', '.join(causes)}" if causes else " - no cause found")
        return spoken, panel, log

    # ------------------------------------------------------------- reference
    @staticmethod
    def _ref(reference, key, pct):
        grid, values = reference.get("grid"), reference.get(key)
        if not grid or not values:
            return None
        return values[int(round(pct * grid)) % grid]

    @staticmethod
    def _where(reference, pct):
        if reference is None:
            return "Last mistake"
        segs = reference.get("segments", [])
        length = reference.get("track_length_m") or 0
        for k, seg in enumerate(segs):
            a, b = seg["start_pct"], seg["end_pct"]
            if (a <= pct < b) if a <= b else (pct >= a or pct < b):
                name = seg["name"]
                if seg.get("kind") == "straight" and length:
                    # a long straight can hold a flat-out corner (130R): say where on it
                    into = ((pct - a) % 1.0) * length
                    left = ((b - pct) % 1.0) * length
                    if into > WHERE_EXIT_M:
                        after = segs[(k + 1) % len(segs)]["name"]
                        if left <= WHERE_BEFORE_M:
                            return f"Before {after}"
                        return f"{int(round(into / 100.0)) * 100} meters {name[0].lower() + name[1:]}"
                return name[0].upper() + name[1:]
        return "Last mistake"

    @staticmethod
    def _brake_late_m(reference, pct):
        grid, brake, length = reference.get("grid"), reference.get("brake"), reference.get("track_length_m")
        if not grid or not brake or not length:
            return None
        onsets = [k / grid for k in range(grid) if brake[k] >= 0.1 and brake[k - 1] < 0.1]
        if not onsets:
            return None
        nearest = min(onsets, key=lambda o: abs(signed_gap(pct, o)))
        late = signed_gap(pct, nearest) * length
        return late if abs(late) <= CAUSE_BRAKE_MAX_M else None

    @staticmethod
    def _throttle_early_m(reference, piece):
        """How much sooner than the reference you reached 80% throttle after the slowest point."""
        grid, speed, throttle = reference.get("grid"), reference.get("speed"), reference.get("throttle")
        length = reference.get("track_length_m")
        if not piece or not grid or not speed or not throttle or not length:
            return None
        low = min(range(len(piece)), key=lambda j: piece[j][2])
        mine = next((s[1] for s in piece[low:] if s[4] >= 0.8), None)
        if mine is None:
            return None
        k0, span = int(round(piece[low][1] * grid)), int(100.0 / length * grid)
        ref_low = min(((k0 + d) % grid for d in range(-span, span + 1)), key=lambda k: speed[k])
        for step in range(2 * span):
            k = (ref_low + step) % grid
            if throttle[k] >= 0.8:
                early = signed_gap(k / grid, mine) * length
                return early if abs(early) <= CAUSE_BRAKE_MAX_M else None
        return None
