"""corners: from coach_rev4.6.py (rev 5.0 split)."""
from .base import *  # noqa: F401,F403
from .locks import crossed
from .textfmt import signed_gap


def reference_technique(reference, seg):
    """How the reference lap took one corner: where the braking (or lift) starts,
    the slowest speed, time off both pedals, and where full throttle returns."""
    grid, times = reference.get("grid"), reference.get("time")
    thr, brk, spd = reference.get("throttle"), reference.get("brake"), reference.get("speed")
    if not grid or not times or not thr or not brk or not spd or "apex_pct" not in seg:
        return None
    i0 = int(round(seg["start_pct"] * grid)) % grid
    count = (int(round(seg["end_pct"] * grid)) - i0) % grid
    steps = [(i0 + k) % grid for k in range(count + 1)]
    braked = any(brk[i] >= 0.1 for i in steps)
    onset = next((i for i in steps if (brk[i] >= 0.1 if braked else thr[i] < 0.5)), None)
    onsets, releases, on, armed = [], [], False, False   # every separate brake application
    for i in steps:
        if brk[i] >= 0.1 and not on:
            onsets.append(i / grid)
            releases.append(None)
            on, armed, onset_kph = True, False, spd[i]
        elif brk[i] < 0.05:
            on = False
        if onsets:
            if brk[i] >= RELEASE_LEVEL:
                armed = True
            elif armed:                           # the last drop below the level counts
                releases[-1] = (i / grid, spd[i], onset_kph)
                armed = False
    if not braked and onset is not None:
        onsets, releases = [onset / grid], [None]
    first_hits = []                                    # mean brake over the first 0.3 s of each stop
    for o in onsets:
        i = int(round(o * grid)) % grid
        vals = []
        for k in range(grid // 10):
            j = (i + k) % grid
            dt = times[j] - times[i] if j >= i else None
            if dt is None or dt > FIRST_HIT_S:
                break
            vals.append(brk[j])
        first_hits.append(sum(vals) / len(vals) if vals and braked else None)
    low = min(steps, key=lambda i: spd[i])
    coast = 0.0
    for a, b in zip(steps, steps[1:]):
        if brk[a] < 0.05 and thr[a] < 0.05:
            coast += (times[b] - times[a]) if b > a else 0.0
    after = steps[steps.index(low):]
    pickup = next((i for i in after if thr[i] >= 0.95), None)
    dips, peak, in_dip = [], None, False                   # lifts on the exit of the reference lap
    for i in after:
        if in_dip:
            if thr[i] >= 0.5:
                in_dip, peak = False, thr[i]
        elif thr[i] >= 0.5 and (peak is None or thr[i] > peak):
            peak = thr[i]
        elif peak is not None and thr[i] < peak - DIP_DROP and thr[i] < 0.5:
            dips.append(i / grid)
            in_dip = True
    return {"braked": braked, "dips": dips, "first_hits": first_hits, "onsets": onsets, "releases": releases, "names": seg.get("brake_names"),
            "onset_pct": None if onset is None else onset / grid,
            "min_kph": spd[low], "coast_s": coast,
            "pickup_pct": None if pickup is None else pickup / grid}


class CornerTimer:
    """Times each corner of the lap against the reference.

    Feed it lap position and session time every tick. It returns
      results: [(corner name, seconds through it, delta vs reference)]
      cue:     (corner name, delta) to speak now, or None
    """

    def __init__(self, reference, min_delta=0.1, losses_only=False, advance_s=0.0, track_length_m=None):
        self.segments = self._advanced(reference, advance_s)
        self.grid = reference.get("grid")
        self.track_m = reference.get("track_length_m") or track_length_m
        for seg in self.segments:
            seg["tech"] = reference_technique(reference, seg) if seg.get("kind") == "corner" else None
        self._file_tech = [seg["tech"] for seg in self.segments]
        # pieces of track that cross the start/finish line
        self.wrap_names = {seg["name"] for seg in self.segments
                           if (seg["end_pct"] - seg["start_pct"]) % 1.0 != seg["end_pct"] - seg["start_pct"]}
        self.causes_on = True     # causes compare with the lap on file, so only in that mode
        self._file_lap = (reference.get("lap_time"), reference.get("time"))
        self._file_times = [seg["ref_time"] for seg in self.segments]
        self._split(self._file_lap)
        self.active = True        # False while waiting for the first session lap
        self.exit_traces = {}     # corner -> last 5 clean exit throttle traces
        self.best_pass = {}       # corner -> (seconds, brake applications) of your fastest clean pass
        self.exit_steer = {}      # corner -> last 8 clean exit steering traces
        self.wide_events = []     # (corner, extra lock) for exits run wide on the throttle, for the main loop
        self.min_delta = min_delta
        self.losses_only = losses_only
        self.reset()

    @staticmethod
    def _advanced(reference, advance_s):
        """Move every corner's end point earlier by advance_s of reference time,
        so cues start that much sooner, and re-time the corners to match."""
        segments = [dict(seg) for seg in reference["segments"]]
        grid, times, lap_time = reference.get("grid"), reference.get("time"), reference.get("lap_time")
        if not advance_s or not grid or not times or len(segments) < 2:
            return segments

        def between(i0, i1):
            return times[i1] - times[i0] if i1 >= i0 else lap_time - times[i0] + times[i1]

        cuts = []
        for seg in segments:
            end = int(round(seg["end_pct"] * grid)) % grid
            cut = end
            while between(cut, end) < advance_s and (end - cut) % grid < grid // 20:
                cut = (cut - 1) % grid
            cuts.append(cut)
        for k, seg in enumerate(segments):
            seg["start_pct"] = round(cuts[k - 1] / grid, 5)
            seg["end_pct"] = round(cuts[k] / grid, 5)
            seg["ref_time"] = round(between(cuts[k - 1], cuts[k]), 3)
        return segments

    def _split(self, lap):
        """Reference time for the entry (start to slowest point) and the exit
        (slowest point to cue) of every corner, from a lap's time grid."""
        lap_time, times = (lap[0], lap[1]) if lap else (None, None)
        for seg in self.segments:
            seg["ref_entry"] = seg["ref_exit"] = None
            if not self.grid or not times or lap_time is None or "apex_pct" not in seg:
                continue
            i0, ia, i1 = (int(round(seg[key] * self.grid)) % self.grid
                          for key in ("start_pct", "apex_pct", "end_pct"))
            between = lambda a, b: times[b] - times[a] if b >= a else lap_time - times[a] + times[b]
            if (ia - i0) % self.grid < (i1 - i0) % self.grid:        # apex lies inside the corner
                seg["ref_entry"], seg["ref_exit"] = between(i0, ia), between(ia, i1)

    def use_file(self):
        """Compare against the reference lap on file."""
        for seg, seconds in zip(self.segments, self._file_times):
            seg["ref_time"] = seconds
        self._split(self._file_lap)
        for seg, tech in zip(self.segments, self._file_tech):
            seg["tech"] = tech
        self.active = True
        self.causes_on = True
        self.waiting = []

    def use_lap(self, lap):
        """Compare against a lap driven this session: (lap time, time at each grid point[, traces]).
        With the speed, throttle and brake traces recorded, the causes compare with that lap too.
        With no lap yet, corner timing pauses."""
        self.waiting = []
        self.causes_on = False
        for seg, tech in zip(self.segments, self._file_tech):
            seg["tech"] = tech
        if lap is None or not self.grid:
            self.active = False
            return
        lap_time, times = lap[0], lap[1]
        traces = lap[2] if len(lap) > 2 else None
        if traces:
            ref = {"grid": self.grid, "time": times, "lap_time": lap_time, **traces}
            techs = [reference_technique(ref, seg) if seg.get("kind") == "corner" else None
                     for seg in self.segments]
            if all(t is not None for t, seg in zip(techs, self.segments) if seg.get("kind") == "corner"):
                for seg, tech in zip(self.segments, techs):
                    seg["tech"] = tech
                self.causes_on = True
        for seg in self.segments:
            i0 = int(round(seg["start_pct"] * self.grid)) % self.grid
            i1 = int(round(seg["end_pct"] * self.grid)) % self.grid
            seg["ref_time"] = times[i1] - times[i0] if i1 >= i0 else lap_time - times[i0] + times[i1]
        self._split(lap)
        self.active = True

    def reset(self):
        self.prev_pct = None
        self.prev_time = None
        self.last_index = None    # segment whose end we crossed most recently
        self.last_cross = None    # session time of that crossing
        self.apex_cross = None    # session time at the slowest point of the corner in progress
        self.spoiled = None       # why the piece in progress does not count ("off track", ...)
        self.waiting = []         # (name, delta, entry delta, exit delta, cause) since the last cue
        self._new_live()

    def _new_live(self):
        """What you did in the corner in progress."""
        self.live = {"onset_pct": None, "min_kph": None, "min_pct": None, "coast_s": 0.0, "pickup_pct": None,
                     "onsets": [], "releases": [], "armed": False, "on_brake": False, "lift_s": 0.0,
                     "thr_peak": None, "in_dip": False, "dips": [], "trace": [],
                     "clock": 0.0, "hits": [], "exit": None}

    def _watch(self, pct, dt, speed, throttle, brake, steer=None, yaw=None):
        seg = self.segments[(self.last_index + 1) % len(self.segments)]
        if throttle is not None and throttle < 0.5:
            self.live["lift_s"] += dt
        tech = seg.get("tech")
        if not tech:
            return
        live, kph = self.live, speed * 3.6
        if live["onset_pct"] is None and (brake >= 0.1 if tech["braked"] else throttle < 0.5):
            live["onset_pct"] = pct
            if not tech["braked"]:
                live["onsets"].append(pct)
        if tech["braked"]:
            if brake >= 0.1 and not live["on_brake"]:
                live["onsets"].append(pct)
                live["hits"].append([live["clock"], 0.0, 0])
                live["releases"].append(None)
                live["on_brake"], live["armed"], live["onset_kph"] = True, False, kph
            elif brake < 0.05:
                live["on_brake"] = False
            if live["releases"]:
                if brake >= RELEASE_LEVEL:
                    live["armed"] = True
                elif live["armed"]:
                    live["releases"][-1] = (pct, kph, live["onset_kph"])
                    live["armed"] = False
        live["trace"].append((pct, throttle, steer, yaw))
        live["clock"] += dt
        for hit in live["hits"]:                         # brake over the first 0.3 s of each stop
            if live["clock"] - hit[0] <= FIRST_HIT_S:
                hit[1] += brake
                hit[2] += 1
        if live["min_kph"] is None or kph < live["min_kph"]:
            live["min_kph"], live["min_pct"], live["pickup_pct"] = kph, pct, None
            live["thr_peak"], live["in_dip"], live["dips"] = None, False, []   # exit starts after the slowest point
        elif live["in_dip"]:
            if throttle >= 0.5:
                live["in_dip"], live["thr_peak"] = False, throttle
        elif throttle >= 0.5 and (live["thr_peak"] is None or throttle > live["thr_peak"]):
            live["thr_peak"] = throttle
        elif live["thr_peak"] is not None and throttle < live["thr_peak"] - DIP_DROP and throttle < 0.5:
            live["dips"].append(pct)
            live["in_dip"] = True
        if brake < 0.05 and throttle < 0.05:
            live["coast_s"] += dt
        if throttle >= 0.95 and live["pickup_pct"] is None and live["onset_pct"] is not None:
            live["pickup_pct"] = pct

    def new_session(self):
        """Lap-to-lap history belongs to one session: a new one starts it again."""
        self.exit_traces = {}
        self.best_pass = {}

    def _cause(self, seg, delta, seconds=None):
        """The biggest measurable reason for a loss in this corner, or None."""
        tech, live = seg.get("tech"), self.live
        if not self.causes_on or not tech or delta < 0.1 or live["min_kph"] is None:
            return None, None, {}
        found, measured = [], {}
        meters = (lambda gap: gap * self.track_m) if self.track_m else None
        if meters and tech["onsets"] and live["onsets"]:
            # pair each of your brake applications with the nearest one on the reference lap;
            # in a group such as 100 R and the hairpin, that keeps each brake point separate
            best = None
            for mine in live["onsets"]:
                which = min(range(len(tech["onsets"])),
                            key=lambda j: abs(signed_gap(tech["onsets"][j], mine)))
                early = meters(signed_gap(tech["onsets"][which], mine))         # + = you were earlier
                if abs(early) <= CAUSE_BRAKE_MAX_M and (best is None or abs(early) > abs(best[0])):
                    best = (early, which)
            if best is not None:
                early, which = best
                measured["brake_early_m"] = early
                verb = "Braked" if tech["braked"] else "Lifted"
                where = ""
                if len(tech["onsets"]) > 1:
                    names = tech.get("names") or []
                    where = (f" into {names[which]}" if which < len(names)
                             else f" at brake point {which + 1}")
                if early >= CAUSE_BRAKE_M:
                    found.append((early / CAUSE_BRAKE_M, f"{verb} {early:.0f} meters early{where}",
                                   f"{verb.lower()} early{where}"))
        # releasing the brake late: same brake point, but held hard for longer
        release = None
        if meters and tech["braked"] and tech.get("releases") and live["releases"]:
            for m, mine in enumerate(live["onsets"]):
                which = min(range(len(tech["onsets"])),
                            key=lambda j: abs(signed_gap(tech["onsets"][j], mine)))
                early = meters(signed_gap(tech["onsets"][which], mine))
                ref_rel, my_rel = tech["releases"][which], live["releases"][m]
                # only where the brake point matches; braking early or late is its own cause
                if abs(early) >= CAUSE_BRAKE_M or ref_rel is None or my_rel is None:
                    continue
                # speed taken off before letting go, compared with the reference
                extra = (my_rel[2] - my_rel[1]) - (ref_rel[2] - ref_rel[1])
                target = my_rel[2] - (ref_rel[2] - ref_rel[1])
                if release is None or extra > release[0]:
                    release = (extra, which, target, meters(signed_gap(my_rel[0], ref_rel[0])))
        if release is not None:
            measured["release_extra_kph"] = release[0]
            measured["release_late_m"] = release[3]
        slower = tech["min_kph"] - live["min_kph"]
        measured["apex_slower_kph"] = slower
        if slower >= CAUSE_APEX_KPH:
            late = measured.get("brake_early_m", 0.0) <= -CAUSE_BRAKE_M
            if release is not None and release[0] >= CAUSE_RELEASE_KPH:
                # the slow apex is the result; staying on the brake too long is the cause
                slower_off, which, target, _ = release
                names = tech.get("names") or []
                where = f" into {names[which]}" if len(tech["onsets"]) > 1 and which < len(names) else ""
                target = int(round(target / 5.0) * 5)
                found.append((slower / CAUSE_APEX_KPH,
                              f"Over-braked by {slower_off:.0f}{where}. Release at {target}",
                              f"off the brake at {target}{where}"))
            else:
                text = f"{'Braked late, ' if late else ''}{slower:.0f} slower at the apex"
                found.append((slower / CAUSE_APEX_KPH, text[0].upper() + text[1:],
                              "braked late" if late else "slow apex"))
        # recovery inputs: a second brake application mid-corner, or a lift on the exit,
        # that the reference lap does not have
        # ...and that your own fastest pass this session does not have either
        mine_best = self.best_pass.get(seg["name"])
        fewer_on_best = mine_best is None or len(live["onsets"]) > mine_best[1]
        if meters and tech["braked"] and len(live["onsets"]) > len(tech["onsets"]) and fewer_on_best:
            far = [meters(min(abs(signed_gap(r, mine)) for r in tech["onsets"])) for mine in live["onsets"][1:]]
            if far and max(far) >= RECOVERY_MATCH_M:
                measured["recovery"] = "second brake"
                found.append((1.5 + delta, "Second brake mid-corner. Commit", "second brake, commit"))
        if meters and live["dips"]:
            ref_dips = tech.get("dips") or []
            new = [d for d in live["dips"]
                   if not any(abs(meters(signed_gap(d, r))) <= DIP_MATCH_M for r in ref_dips)]
            if new:
                measured["recovery"] = measured.get("recovery", "") + ("; " if "recovery" in measured else "") \
                    + "lift on exit"
                found.append((1.4 + delta, "Lifted on the exit. Smooth throttle", "lift on the exit"))
        # a soft first hit: same brake point, but less pressure in the first 0.3 s of the stop
        if meters and tech["braked"] and tech.get("first_hits") and live["hits"]:
            for m, mine in enumerate(live["onsets"][:len(live["hits"])]):
                which = min(range(len(tech["onsets"])),
                            key=lambda j: abs(signed_gap(tech["onsets"][j], mine)))
                early = meters(signed_gap(tech["onsets"][which], mine))
                ref_hit = tech["first_hits"][which]
                t0, total, n = live["hits"][m]
                if abs(early) >= CAUSE_BRAKE_M or ref_hit is None or n == 0:
                    continue
                drop = ref_hit - total / n
                if drop > measured.get("first_hit_drop", -1.0):
                    measured["first_hit_drop"] = drop
            drop = measured.get("first_hit_drop")
            # a slow apex means too much brake overall: then a softer start is not the problem
            if drop is not None and drop >= FIRST_HIT_DROP and slower < CAUSE_APEX_KPH and CAR.get("abs", True):
                found.append((drop / FIRST_HIT_DROP, f"Soft first hit, {drop * 100:.0f} percent less brake than the reference. Firmer first press",
                              "firmer first press"))
        wide = self.running_wide(seg)
        if wide is not None:
            measured["wide_extra_lock"] = wide
            found.append((1.0 + wide, f"Running wide on the throttle, {wide * 100:.0f} percent more lock. "
                                       f"Ease the entry", "running wide on throttle"))
        extra = live["coast_s"] - tech["coast_s"]
        measured["coast_extra_s"] = extra
        if extra >= CAUSE_COAST_S:
            found.append((extra / CAUSE_COAST_S, f"Coasting {extra:.1f}", "coasting"))
        if meters and tech["pickup_pct"] is not None and live["pickup_pct"] is not None:
            late_m = meters(signed_gap(live["pickup_pct"], tech["pickup_pct"]))  # + = you were later
            measured["throttle_late_m"] = late_m
            # Logged only. In replays "late on the throttle" did not line up with time
            # lost on the exit, so it is not spoken until it has been validated.
        if not found:
            return None, None, measured
        top = max(found)
        measured["_short"] = top[2]
        return top[1], top[2], measured

    def update(self, pct, session_time, speed=None, throttle=None, brake=None, steer=None, yaw=None):
        results, cue = [], None
        if speed is not None and self.prev_time is not None and self.last_index is not None:
            self._watch(pct, min(max(session_time - self.prev_time, 0.0), 0.1), speed, throttle, brake,
                        None if steer is None else abs(steer), None if yaw is None else abs(yaw))
        if self.prev_pct is None:
            self.prev_pct, self.prev_time = pct, session_time
            return results, cue
        step = (pct - self.prev_pct) % 1.0
        if step > MAX_STEP_PCT:               # reset to pits, tow, or driving backwards
            self.reset()
            self.prev_pct, self.prev_time = pct, session_time
            return results, cue
        if step > 0:
            crossed = []
            for index, seg in enumerate(self.segments):
                ahead = (seg["end_pct"] - self.prev_pct) % 1.0
                if 0 < ahead <= step:
                    crossed.append((ahead, 1, index))
                if seg.get("ref_entry") is not None:
                    ahead = (seg["apex_pct"] - self.prev_pct) % 1.0
                    if 0 < ahead <= step:
                        crossed.append((ahead, 0, index))
            for ahead, is_end, index in sorted(crossed):
                t_cross = self.prev_time + (ahead / step) * (session_time - self.prev_time)
                seg = self.segments[index]
                if not is_end:                                # slowest point of this corner
                    if self.last_index == (index - 1) % len(self.segments):
                        self.apex_cross = t_cross
                    continue
                pushing = seg.get("kind") != "straight" or self.live["lift_s"] < STRAIGHT_LIFT_S
                if self.last_index == (index - 1) % len(self.segments) and pushing:
                    seconds = t_cross - self.last_cross
                    delta = seconds - seg["ref_time"]
                    entry = exit_ = None
                    if seg.get("ref_entry") is not None and self.apex_cross is not None \
                            and self.last_cross < self.apex_cross < t_cross:
                        entry = (self.apex_cross - self.last_cross) - seg["ref_entry"]
                        exit_ = (t_cross - self.apex_cross) - seg["ref_exit"]
                    self.live["exit"] = self._exit_bins(seg) if seg.get("kind") != "straight" else None
                    if self.spoiled is None and seg.get("kind") != "straight":
                        wide = self.running_wide(seg)
                        if wide is not None:
                            self.wide_events.append((seg["name"], wide))
                    cause, short_cause, measured = self._cause(seg, delta, seconds) if self.spoiled is None \
                        else (None, None, {})
                    if self.spoiled is None and seg.get("kind") != "straight":
                        held = self.best_pass.get(seg["name"])
                        if held is None or seconds < held[0]:
                            self.best_pass[seg["name"]] = (seconds, len(self.live["onsets"]))
                    results.append((seg["name"], seconds, delta, entry, exit_, self.spoiled, cause, measured))
                    if self.spoiled is None and seg.get("kind") != "straight":
                        self._keep_exit(seg)
                    if seg.get("kind") != "straight" and self.spoiled is None:   # straights: logged only
                        after = self.segments[(index + 1) % len(self.segments)]
                        short = after.get("kind") == "straight" and after["ref_time"] < SPLIT_ROOM_S
                        self.waiting.append((seg["name"], delta, None if short else entry,
                                             None if short else exit_, None if short else cause,
                                             short_cause if short else None))
                self.last_index, self.last_cross, self.apex_cross = index, t_cross, None
                self.spoiled = None
                self._new_live()
                if seg["speak"]:
                    cue = self._pick()
                    self.waiting = []
        self.prev_pct, self.prev_time = pct, session_time
        return results, cue

    def _exit_bins(self, seg, bins=10):
        """Throttle and steering from the reference's slowest point to the end of the corner,
        in equal steps: ([throttle], [steering or None]), or None."""
        if "apex_pct" not in seg or not self.live["trace"]:
            return None
        a = seg["apex_pct"]
        span = (seg["end_pct"] - a) % 1.0
        if span <= 0 or span > 0.2:
            return None
        sums, steers, counts, scounts = [0.0] * bins, [0.0] * bins, [0] * bins, [0] * bins
        yaws = [0.0] * bins
        for pct, thr, st, yw in self.live["trace"]:
            x = (pct - a) % 1.0
            if x < span and thr is not None:
                k = min(bins - 1, int(x / span * bins))
                sums[k] += thr
                counts[k] += 1
                if st is not None and yw is not None:
                    steers[k] += st
                    yaws[k] += yw
                    scounts[k] += 1
        if min(counts) == 0:
            return None
        thr = [v / c for v, c in zip(sums, counts)]
        if min(scounts) == 0:
            return thr, None
        st = [v / c for v, c in zip(steers, scounts)]
        gain = [(y / c) / (v / c) if v / c > 0.05 else None for v, y, c in zip(steers, yaws, scounts)]
        return thr, (st, gain)

    def _keep_exit(self, seg):
        found = self.live.get("exit")
        if not found:
            return
        thr, sg = found
        self.exit_traces.setdefault(seg["name"], deque(maxlen=5)).append(thr)
        if sg is not None:
            self.exit_steer.setdefault(seg["name"], deque(maxlen=8)).append(sg)

    def running_wide(self, seg):
        """(extra lock as a fraction, e.g. 0.4 = 40% more) when the exit just driven had much more
        steering than your usual at the same spot while on the throttle: the car pushing wide
        under power. In the Monza replays this, not the full-throttle point, set the offs apart."""
        found = self.live.get("exit")
        usual = self.exit_steer.get(seg["name"])
        if not found or found[1] is None or not usual or len(usual) < WIDE_LAPS:
            return None
        thr, (st, gain) = found
        worst = None
        for k in range(len(st)):
            base = statistics.median(u[0][k] for u in usual)
            gains = [u[1][k] for u in usual if u[1][k] is not None]
            if not gains or gain[k] is None:
                continue
            base_gain = statistics.median(gains)
            if thr[k] >= WIDE_THROTTLE and st[k] >= WIDE_MIN_RAD * CAR["steer_scale"] and base > 0.05 \
                    and st[k] >= WIDE_LOCK * base \
                    and gain[k] <= WIDE_GAIN * base_gain:
                extra = st[k] / base - 1
                worst = extra if worst is None else max(worst, extra)
        return worst

    def corner_at(self, pct):
        """(corner, "entry" or "exit") for a lap position: the straight after a corner is its exit."""
        for seg in self.segments:
            span = (seg["end_pct"] - seg["start_pct"]) % 1.0
            if (pct - seg["start_pct"]) % 1.0 < span:
                if seg["name"].startswith("After "):
                    return seg["name"][6:], "exit"
                apex = seg.get("apex_pct")
                if apex is None:
                    return seg["name"], "exit"
                return seg["name"], ("exit" if (pct - seg["start_pct"]) % 1.0 >= (apex - seg["start_pct"]) % 1.0
                                     else "entry")
        return None, None

    def throttle_variance(self):
        """(spread, corner) for the corner whose exit throttle changes most from lap to lap, or None."""
        worst = None
        for name, traces in self.exit_traces.items():
            if len(traces) < VAR_LAPS:
                continue
            spread = statistics.mean(statistics.pstdev(col) for col in zip(*traces))
            if worst is None or spread > worst[0]:
                worst = (spread, name)
        return worst

    def spoil(self, reason):
        """An off-track or incident: the piece of track in progress gets no time cue."""
        if self.spoiled is None:
            self.spoiled = reason

    def _pick(self):
        best = None
        for name, delta, entry, exit_, cause, short in self.waiting:
            if abs(delta) > MAX_SPOKEN_DELTA:
                continue
            if self.losses_only and delta < 0:
                continue
            if round(abs(delta), 1) < self.min_delta:
                continue
            if best is None or abs(delta) > abs(best[1]):
                best = (name, delta, entry, exit_, cause, short)
        return best


class LapRecorder:
    """Records each lap as you drive and keeps the best clean one of the session,
    in the same form as the reference file (time at each grid point)."""

    def __init__(self, grid):
        self.grid = grid
        self.best = None          # (lap time, [time at each grid point])
        self.interrupt()

    def interrupt(self):
        """Pit road or reset: the lap in progress does not count."""
        self._samples = []
        self._start = None
        self._prev = None
        self._dirty = False

    def spoil(self):
        """An off-track or incident: this lap cannot become the session best."""
        self._dirty = True

    def update(self, pct, session_time, kph=None, throttle=None, brake=None):
        """Returns True when the lap just finished is a new session best."""
        if self._prev is None:
            self._prev = (pct, session_time)
            return False
        prev_pct, prev_time = self._prev
        self._prev = (pct, session_time)
        step = (pct - prev_pct) % 1.0
        if step > MAX_STEP_PCT:
            self._samples, self._start = [], None
            return False
        if step == 0:
            return False
        new_best = False
        if pct < prev_pct:                                   # crossed the line
            t_line = prev_time + (1.0 - prev_pct) / step * (session_time - prev_time)
            if self._start is not None and not self._dirty:
                new_best = self._finish(t_line)
            first = (0.0, t_line, kph, throttle, brake)
            self._samples, self._start, self._dirty = [first], t_line, False
        if self._start is not None:
            self._samples.append((pct, session_time, kph, throttle, brake))
        return new_best

    def _finish(self, t_line):
        lap_time = t_line - self._start
        last = self._samples[-1] if self._samples else (0.0, t_line, None, None, None)
        samples = self._samples + [(1.0, t_line) + tuple(last[2:])]
        if lap_time < 20 or len(samples) < 300:
            return False
        if self.best is not None and lap_time >= self.best[0]:
            return False
        has = all(v is not None for smp in samples for v in smp[2:])
        times, j = [], 0
        traces = {"speed": [], "throttle": [], "brake": []} if has else None
        for k in range(self.grid):
            x = k / self.grid
            while j < len(samples) - 2 and samples[j + 1][0] < x:
                j += 1
            a, b = samples[j], samples[j + 1]
            f = min(max((x - a[0]) / (b[0] - a[0]), 0.0), 1.0) if b[0] > a[0] else 0.0
            times.append(a[1] + f * (b[1] - a[1]) - self._start)
            if has:
                for n, key in ((2, "speed"), (3, "throttle"), (4, "brake")):
                    traces[key].append(a[n] + f * (b[n] - a[n]))
        self.best = (lap_time, times, traces) if has else (lap_time, times)
        return True
