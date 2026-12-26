"""fuel: use per lap, laps to go and the amount to add (rev 6.0: exact to 0.2 lap).

What is counted
  - Use per lap: the mean of your last green laps, without the odd ones out.
  - Laps to go in a timed race: the flag falls the first time the leader crosses the line
    after the clock reaches zero. The time lost in a pit stop is counted, yours and the
    leader's (stops cost about 28 s; measured from your own stops when there are any).
  - "Too close to call": when a few seconds decide between two lap counts, `more` is set and
    the fuel covers the longer race.
  - Remembered per car and track in cars\\<car>_<track>_fuel.json: use per lap, fuel used
    before the start line, time lost in a stop. So the first lap of a race has numbers.
"""
from .base import *  # noqa: F401,F403


class FuelMonitor:
    """Fuel per lap from the line crossings, and laps to go from the session clock or lap count."""

    def __init__(self):
        self.used = []            # litres per green lap
        self.lap_times = []
        self.last_fuel = None
        self.last_to_go = None    # laps to go at the last fuel check
        self.more = False         # it could be one lap more than last_to_go
        self.margin = FUEL_MARGIN_LAPS  # laps spare to fuel for (the driver's setting)
        self.path = None
        self.known = {}           # from earlier sessions: rate, lap_time, formation, stop_loss
        self.grid_fuel = None
        self.line_time = None     # stop time lost: (time, laps counted) at the last line before the pits
        self.in_stop = None

    # ---------------------------------------------------------------- remembered numbers
    def open(self, path):
        """The numbers of this car and track from earlier sessions."""
        self.path, self.known = path, {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.known = {k: float(data[k]) for k in ("rate", "lap_time", "formation", "stop_loss")
                          if isinstance(data.get(k), (int, float)) and data[k] > 0}
        except Exception:
            pass

    def save(self, track=""):
        """Keep what was measured for next time (needs 3 green laps)."""
        if self.path is None or len(self.used) < 3:
            return False
        data = dict(self.known, rate=round(self.rate(), 4))
        if self.lap() is not None:
            data["lap_time"] = round(self.lap(), 3)
        data["track"], data["updated"] = track, datetime.now().strftime("%Y-%m-%d %H:%M")
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_text(json.dumps(data, indent=1), encoding="utf-8")
        return True

    # ---------------------------------------------------------------- measuring
    def restart(self):
        """After a stop, a tow or a reset: the next lap's fuel use is not a full green lap."""
        self.last_fuel = None

    def line(self, fuel, lap_time, green):
        if fuel is None:
            return
        if self.last_fuel is not None and green:
            used = self.last_fuel - fuel
            if 0.05 < used < 30.0:                       # a refuel or a reset is not fuel use
                self.used.append(used)
                self.used = self.used[-8:]
            if lap_time and lap_time > 0:
                self.lap_times.append(lap_time)
                self.lap_times = self.lap_times[-6:]
        self.last_fuel = fuel

    def grid(self, fuel):
        """Fuel on the grid, before the pace lap."""
        if self.grid_fuel is None and fuel:
            self.grid_fuel = fuel

    def start_line(self, fuel):
        """First time over the line in a race: what the pace lap used."""
        if self.grid_fuel is not None and fuel is not None:
            used = self.grid_fuel - fuel
            rate = self.rate()
            if used > 0.05 and (rate is None or used < 1.5 * rate):
                self.known["formation"] = round(used, 3)
        self.grid_fuel = None

    def crossing(self, now, on_pit_road):
        """Every line crossing in a race: the time a stop costs is measured from the lines around it."""
        if self.in_stop is not None:
            self.in_stop[1] += 1
            if not on_pit_road and self.in_stop[2]:            # back on track, one full crossing later
                lap = self.lap()
                if lap is not None:
                    loss = (now - self.in_stop[0]) - self.in_stop[1] * lap
                    if 10.0 < loss < 60.0:                     # a repair or a long tow is not a normal stop
                        self.known["stop_loss"] = round(loss, 1)
                self.in_stop = None
        self.line_time = now

    def pit_in(self):
        if self.line_time is not None and self.in_stop is None:
            self.in_stop = [self.line_time, 0, False]

    def pit_out(self):
        if self.in_stop is not None:
            self.in_stop[2] = True

    # ---------------------------------------------------------------- numbers
    def rate(self):
        """Litres per lap: the mean of the last green laps, without laps far from the middle one
        (a spin, a cool-down lap). From earlier sessions until there are two laps."""
        if len(self.used) < 2 and self.known.get("rate"):
            return self.known["rate"]
        if not self.used:
            return None
        middle = statistics.median(self.used)
        near = [u for u in self.used if abs(u - middle) <= 0.08 * middle]
        return statistics.mean(near or self.used)

    def lap(self):
        return statistics.median(self.lap_times[-5:]) if self.lap_times else self.known.get("lap_time")

    def stop_loss(self):
        return self.known.get("stop_loss", STOP_LOSS_S)

    def need(self, fuel, to_go, more=None):
        """Litres to add to finish with the margin spare (for the longer race when it is too close)."""
        rate = self.rate()
        if rate is None or fuel is None or to_go is None:
            return None
        extra = 1.0 if (self.more if more is None else more) else 0.0
        return (to_go + extra + self.margin) * rate - fuel

    def forecast(self, time_remain, laps_remain, my_pct=0.0, leader=None, my_loss=0.0, leader_loss=0.0):
        """(laps still to drive from where you are, could it be one more), or (None, False).
        leader = (lap fraction done, lap time) of the overall leader, from the live car arrays.
        my_loss, leader_loss: seconds of a pit stop still to come."""
        if laps_remain is not None and 0 < laps_remain < 10000:
            return float(laps_remain), False
        my_lap = self.lap()
        if time_remain is None or my_lap is None or time_remain < 0 or time_remain > 7 * 24 * 3600:
            return None, False
        my_pct = min(max(my_pct or 0.0, 0.0), 0.999)
        to_my_line = (1.0 - my_pct) * my_lap + my_loss
        laps = lambda flag: max(0, math.ceil((flag - to_my_line) / my_lap - 1e-6))
        # seconds of pace change that could still move a finish, over what is left of the race
        doubt = FUEL_DOUBT_S + FUEL_DOUBT_LAP_S * time_remain / my_lap
        if leader is not None and leader[1] and leader[1] > 0:
            lead_pct, lead_lap = min(max(leader[0], 0.0), 0.999), leader[1]
            to_lead_line = (1.0 - lead_pct) * lead_lap + leader_loss
            # the leader takes the flag at the first line crossing after the clock runs out
            flag = to_lead_line + max(0, math.ceil((time_remain - to_lead_line) / lead_lap)) * lead_lap
            count = laps(flag)
            more = laps(flag + doubt) > count
            if flag - time_remain < doubt:               # a slightly faster leader starts one more lap
                more = more or laps(flag + lead_lap) > count
        else:                                            # unknown leader: on average half a lap after
            over = time_remain <= 0.0                    # the clock is out: this is the last lap
            count = 0 if over else laps(time_remain + 0.5 * my_lap)
            more = not over and laps(time_remain + my_lap) > count
        return (1.0 - my_pct) + count, more

    def laps_to_go(self, *args, **kwargs):
        return self.forecast(*args, **kwargs)[0]

    def race_plan(self, seconds, laps, tank, faster=1.0):
        """Before the race: dict(laps, more, litres, stops) for the start fuel, or None.
        faster = the leader's lap time over yours (a faster class: below 1)."""
        rate, my_lap = self.rate(), self.lap()
        if rate is None or not ((laps and laps > 0) or (seconds and my_lap)):
            return None
        more = False
        if laps and laps > 0:
            count = int(laps)
        else:
            count, more = self.forecast(seconds, None, 0.0, (0.0, my_lap * faster * 0.997))
            count = int(round(count))
        formation = self.known.get("formation", FORMATION_LAPS * rate)
        litres = (count + (1 if more else 0) + self.margin) * rate + formation
        stops = 0
        if tank and litres > tank + 0.05:
            stops = max(1, math.ceil((litres - tank) / tank - 1e-6))
        return dict(laps=count, more=more, litres=litres, stops=stops, rate=rate, formation=formation)

    # ---------------------------------------------------------------- words
    def amount(self, litres, metric=True):
        """21.4 litres, rounded up to a tenth."""
        if metric:
            return f"{math.ceil(litres * 10 - 1e-6) / 10:.1f} litres"
        return f"{math.ceil(litres / LITRES_PER_GALLON * 100 - 1e-6) / 100:.2f} gallons"

    def status(self, fuel, to_go, tank, metric=True, finished=False):
        """(state, spoken text, panel text) for the fuel key, or None when there is not enough data."""
        if finished:
            return ("done", "Chequered flag. No more fuel needed", "FUEL\nFINISHED")
        rate = self.rate()
        if rate is None or fuel is None:
            return None
        left = fuel / rate
        if to_go is None:
            return ("info", f"Fuel for {left:.1f} laps at {rate:.2f} a lap" if metric else
                    f"Fuel for {left:.1f} laps", f"FUEL {left:.1f} LAPS")
        need = self.need(fuel, to_go)
        spare = left - to_go
        close = ". It could be one lap more, so that is included" if self.more else ""
        if spare < -0.05:
            if tank and need > tank:
                return ("short", f"Fuel: {left:.1f} laps left, {to_go:.1f} to go. Fill up, "
                                 f"and one more stop after that", "FUEL SHORT\nFILL UP")
            add = self.amount(need, metric)
            if spare > -1.0:
                return ("short", f"Fuel: {-spare:.1f} laps short. Lift and coast into the braking zones, "
                                 f"or add {add}", f"FUEL {-spare:.1f} LAPS SHORT\nCOAST OR ADD {add.upper()}")
            return ("short", f"Fuel: {left:.1f} laps left, {to_go:.1f} to go. Add {add}{close}",
                    f"FUEL ADD {add.upper()}")
        if self.more and spare < 1.0:
            return ("tight", f"Fuel on target, {max(spare, 0.0):.1f} laps spare. If it is one lap more, "
                             f"you are {1.0 - spare:.1f} short", f"FUEL +{max(spare, 0.0):.1f}\nMAYBE 1 LAP MORE")
        if spare < self.margin:
            return ("tight", f"Fuel on target, {max(spare, 0.0):.1f} laps spare. No lifting needed",
                    f"FUEL ON TARGET +{max(spare, 0.0):.1f}")
        return ("ok", f"Fuel to the finish, {spare:.1f} laps spare", f"FUEL OK  +{spare:.1f} LAPS")
