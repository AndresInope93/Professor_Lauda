"""detectors: from coach_rev4.6.py (rev 5.0 split)."""
from .base import *  # noqa: F401,F403
from .telemetry import read


class BrakeMonitor:
    """Watches every heavy braking zone and judges the brake bias.

    Per zone it measures counter-steer on entry (rear stepping out), rotation,
    ABS share and, when the sim provides wheel speeds live, front and rear
    slip and lock. Zones are kept per bias setting for the whole session, so a
    new setting can be compared with the one before it."""

    def __init__(self, car=None):
        self.car = car or {}          # what is already known about this car (cars\<car>.json)
        self.wet = False
        self.by_bias = {}
        self.zones = []
        self.bias = None
        self.has_wheels = None
        self._zone = None
        self._prev_time = None

    def update(self, session_time, speed, brake, yaw, lat_accel, steer, abs_on, bias, wheels,
               long_accel=None, pct=None):
        dt = 0.0 if self._prev_time is None else min(max(session_time - self._prev_time, 0.0), 0.1)
        self._prev_time = session_time
        if bias is not None and (self.bias is None or abs(bias - self.bias) > 0.04):
            self.bias = bias
            self.zones = self.by_bias.setdefault(round(bias, 2), [])
            self._zone = None
        if self.has_wheels is None and speed > 10:
            self.has_wheels = wheels is not None
        z = self._zone
        if z is None:
            if brake > 0.2 and speed > 16.7:
                self._zone = {"start_speed": speed, "peak": brake, "dur": 0.0, "cs": 0.0, "abs": 0.0,
                              "fl": 0.0, "rl": 0.0, "fsum": 0.0, "rsum": 0.0, "n": 0, "rot": [],
                              "dpeak": 0.0, "bpeak": 0.0, "drop": 0.0, "lock": 0.0, "pct": pct}
            return
        if brake > 0.05 and speed > 8:
            z["dur"] += dt
            z["peak"] = max(z["peak"], brake)
            z["n"] += 1
            if abs_on:
                z["abs"] += dt
            if abs(yaw) > 0.1 and abs(steer) > 0.05 and yaw * steer < 0:
                z["cs"] += dt
            if brake > 0.1 and abs(lat_accel) > 4.9:
                z["rot"].append(speed * yaw / lat_accel)
            # no ABS: deceleration falling away while the pedal stays on is how a lock-up shows
            # without live wheel speeds
            if long_accel is not None and speed > 15:
                decel = -long_accel
                if decel > z["dpeak"]:
                    z["dpeak"], z["bpeak"] = decel, brake
                if z["dpeak"] > 5 and brake >= 0.9 * z["bpeak"] and decel < (1 - LOCK_DECEL_DROP) * z["dpeak"]:
                    z["drop"] += dt
                    z["lock"] = max(z["lock"], z["drop"])
                else:
                    z["drop"] = 0.0
            if wheels is not None:
                lf, rf, lr, rr = wheels
                if min(lf, rf) / speed - 1 < -0.12:
                    z["fl"] += dt
                if min(lr, rr) / speed - 1 < -0.12:
                    z["rl"] += dt
                z["fsum"] += (lf + rf) / 2 / speed - 1
                z["rsum"] += (lr + rr) / 2 / speed - 1
            return
        self._zone = None                      # zone over
        if z["dur"] >= 0.5 and z["peak"] >= 0.5 and z["start_speed"] > 27 and z["n"]:
            self.zones.append(z)
            del self.zones[:-60]

    def lock_zones(self):
        """No-ABS cars: (lap position, seconds) of every zone with a possible lock-up, all biases."""
        return [(z.get("pct"), z["lock"]) for zs in self.by_bias.values() for z in zs if z["lock"] >= LOCK_HOLD_S]

    def interrupt(self):
        """Pit road, reset or off track: drop the zone in progress."""
        self._zone = None
        self._prev_time = None

    @staticmethod
    def _rotation(zones):
        rots = [sum(z["rot"]) / len(z["rot"]) for z in zones if len(z["rot"]) > 5]
        return sum(rots) / len(rots) if rots else None

    def verdict(self):
        """(what to say, short text for the panel, detail line for the log)"""
        if self.bias is None:
            return ("This car has no brake bias adjuster in the cockpit. Bias is set in the garage.",
                    "BB: SET IN GARAGE", "no in-car brake bias channel")
        bias = f"Bias {self.bias:g}"
        n = len(self.zones)
        if n < BB_MIN_ZONES:
            return (f"{bias}. Not enough braking yet. {n} of {BB_MIN_ZONES} zones.",
                    f"BB: NEED MORE LAPS ({n}/{BB_MIN_ZONES})",
                    f"{n}/{BB_MIN_ZONES} zones at this bias")
        forward, rearward, keep = "BB: MOVE FORWARD", "BB: MOVE REARWARD", "BB: KEEP"
        mean = lambda key: sum(z[key] for z in self.zones) / n
        often = lambda key, limit: sum(z[key] >= limit for z in self.zones) >= max(2, BB_SHARE * n)
        cs, abs_share = mean("cs"), sum(z["abs"] for z in self.zones) / sum(z["dur"] for z in self.zones)
        rot = self._rotation(self.zones)
        detail = f"{n} zones, counter-steer {cs:.2f} s, " + (
            f"ABS {abs_share * 100:.0f}%" if CAR.get("abs", True)
            else f"possible lock-ups {sum(z['lock'] >= LOCK_HOLD_S for z in self.zones)} zones")
        if rot is not None:
            detail += f", rotation {rot:.3f}"
        # compare with the nearest more-forward setting driven this session
        gain = None
        if rot is not None and self.bias is not None:
            others = [(b, self._rotation(zs)) for b, zs in self.by_bias.items()
                      if b > self.bias + 0.04 and len(zs) >= BB_MIN_ZONES]
            others = [(b, r) for b, r in others if r is not None]
            if others:
                other_bias, other_rot = min(others)
                gain = rot - other_rot
                detail += f", rotation gain vs {other_bias:g}: {gain:+.3f}"
        rear_loose = often("cs", BB_COUNTERSTEER_S)
        if self.has_wheels:
            balance = (sum(z["fsum"] for z in self.zones) - sum(z["rsum"] for z in self.zones)) \
                / sum(z["n"] for z in self.zones) * 100
            detail += (f", slip balance {balance:+.2f}, front lock {mean('fl'):.2f} s, "
                       f"rear lock {mean('rl'):.2f} s")
            if rear_loose or often("rl", BB_LOCK_S):
                return f"{bias}. Rear unstable under braking. Move half a percent forward.", forward, detail
            if balance > BB_BALANCE_REAR:
                return f"{bias}. Rears working harder. Try half a percent forward.", forward, detail
            if balance < BB_BALANCE_FRONT or often("fl", BB_LOCK_S):
                return f"{bias}. Fronts working harder. Try half a percent rearward.", rearward, detail
        else:
            detail += ", no wheel speeds in live data"
            if rear_loose:
                return f"{bias}. Rear unstable under braking. Move half a percent forward.", forward, detail
        # The rear is stable. Rotation alone proved too noisy lap to lap to judge a
        # setting, so the direction comes from what is already known about this car.
        known = (self.car.get("brake_bias") or {}).get("wet" if self.wet else "dry")
        if known and self.bias is not None:
            where = "wet" if self.wet else "dry"
            detail += f", usual {where} range {known['min']:g} to {known['max']:g}"
            if self.bias > known["max"] + 0.04:
                usual = known.get("usual", (known["min"] + known["max"]) / 2)
                return (f"{bias}. Rear stable. Your usual {where} setting in this car is "
                        f"{usual:g}. Try half a percent rearward.", rearward, detail)
            if self.bias < known["min"] - 0.04:
                return (f"{bias}. Rear stable, but below the range tested in this car. "
                        f"Keep it or go back.", keep, detail)
            return f"{bias}. Rear stable, inside your usual {where} range. Keep it.", keep, detail
        return f"{bias}. Rear stable. Keep it.", keep, detail


class TrafficWatch:
    """The nearest car physically ahead on track (any class, not on pit road), from the live
    position of every car: gap in metres and how fast it is closing (positive = closing)."""

    def __init__(self):
        self.prev = None
        self.closing = 0.0

    def update(self, ir, my_pct, track_m, t):
        def arr(name):
            try:
                value = ir[name]
            except Exception:
                return None
            return list(value) if isinstance(value, (list, tuple)) else None
        pcts, pits = arr("CarIdxLapDistPct"), arr("CarIdxOnPitRoad") or []
        me = read(ir, "PlayerCarIdx")
        if not pcts or me is None or my_pct is None or not track_m:
            self.prev, self.closing = None, 0.0
            return None
        best = None
        for i, p in enumerate(pcts):
            if i == me or p is None or p < 0 or (i < len(pits) and pits[i]):
                continue
            gap = ((p - my_pct) % 1.0) * track_m
            if 0.5 < gap < 150 and (best is None or gap < best[1]):
                best = (i, gap)
        if best is None:
            self.prev, self.closing = None, 0.0
            return None
        if self.prev is not None and self.prev[0] == best[0] and t > self.prev[2]:
            rate = (self.prev[1] - best[1]) / (t - self.prev[2])
            self.closing = 0.8 * self.closing + 0.2 * rate
        else:
            self.closing = 0.0
        self.prev = (best[0], best[1], t)
        return best[1], self.closing


class SlideWatch:
    """The rear stepping out (yaw against the steering), and how much brake went on during it.
    Returns (seconds, most brake) when a slide is over."""

    def __init__(self):
        self.start = self.last = None
        self.brake = 0.0

    def update(self, t, speed, steer, yaw, brake):
        steer, yaw = steer or 0.0, yaw or 0.0
        sliding = speed > 8 and abs(yaw) > SLIDE_YAW and abs(steer) > 0.1 and (steer > 0) != (yaw > 0)
        if sliding:
            if self.start is None:
                self.start, self.brake = t, 0.0
            self.brake = max(self.brake, brake or 0.0)
            self.last = t
            return None
        if self.start is not None and t - self.last > 0.4:
            seconds, braked = self.last - self.start, self.brake
            self.start = None
            if seconds >= SLIDE_MIN_S:
                return seconds, braked
        return None
