"""fuel: from coach_rev4.6.py (rev 5.0 split)."""
from .base import *  # noqa: F401,F403


class FuelMonitor:
    """Fuel per lap from the line crossings, and laps to go from the session clock or lap count."""

    def __init__(self):
        self.used = []            # litres per green lap
        self.lap_times = []
        self.last_fuel = None
        self.last_call_lap = None
        self.last_state = None
        self.pit_called = False
        self.last_to_go = None    # laps to go at the last fuel check
        self.margin = FUEL_MARGIN_LAPS  # laps spare to fuel for (the driver's setting)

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
                self.used = self.used[-6:]
            if lap_time and lap_time > 0:
                self.lap_times.append(lap_time)
                self.lap_times = self.lap_times[-6:]
        self.last_fuel = fuel

    def rate(self):
        return statistics.median(self.used[-5:]) if self.used else None

    def need(self, fuel, to_go):
        """Litres to add to finish with FUEL_MARGIN_LAPS spare, or None."""
        rate = self.rate()
        if rate is None or fuel is None or to_go is None:
            return None
        return (to_go + self.margin) * rate - fuel

    def lap(self):
        return statistics.median(self.lap_times[-5:]) if self.lap_times else None

    def laps_to_go(self, time_remain, laps_remain, my_pct=0.0, leader=None):
        """Laps you still have to drive from where you are now (the rest of this lap counts as
        a part lap), or None if unknown. leader = (lap fraction done, lap time) of the overall
        leader, from the live car arrays."""
        if laps_remain is not None and 0 < laps_remain < 10000:
            return float(laps_remain)
        my_lap = self.lap()
        if time_remain is None or my_lap is None or time_remain > 7 * 24 * 3600:
            return None
        my_pct = min(max(my_pct or 0.0, 0.0), 0.999)
        to_my_line = (1.0 - my_pct) * my_lap
        # the leader takes the flag at the first line crossing after the clock runs out
        if leader is not None and leader[1] and leader[1] > 0:
            lead_pct, lead_lap = min(max(leader[0], 0.0), 0.999), leader[1]
            to_lead_line = (1.0 - lead_pct) * lead_lap
            flag = to_lead_line + max(0, math.ceil((time_remain - to_lead_line) / lead_lap)) * lead_lap
        else:                                            # unknown leader: on average half a lap after
            flag = max(time_remain, 0.0) + 0.5 * my_lap
        # you finish at your first crossing after the flag
        more = max(0, math.ceil((flag - to_my_line) / my_lap - 1e-6))
        return (1.0 - my_pct) + more

    def status(self, fuel, to_go, tank, metric=True, finished=False):
        """(state, spoken text, panel text) or None when there is not enough data yet."""
        if finished:
            return ("done", "Chequered flag. No more fuel needed", "FUEL\nFINISHED")
        rate = self.rate()
        if rate is None or fuel is None:
            return None
        unit = (lambda litres: f"{math.ceil(litres):.0f} litres") if metric else \
            (lambda litres: f"{math.ceil(litres / LITRES_PER_GALLON * 10) / 10:.1f} gallons")
        left = fuel / rate
        if to_go is None:
            return ("info", f"Fuel for {left:.1f} laps at {rate:.1f} a lap" if metric else
                    f"Fuel for {left:.1f} laps", f"FUEL {left:.1f} LAPS")
        need = (to_go + self.margin) * rate - fuel
        spare = left - to_go
        if spare < -0.05:
            if tank and need > tank:
                return ("short", f"Fuel: {left:.1f} laps left, {to_go:.1f} to go. Fill up, "
                                 f"and one more stop after that", f"FUEL SHORT\nFILL UP")
            if spare > -1.0:
                return ("short", f"Fuel: {-spare:.1f} laps short. Lift and coast into the braking zones, "
                                 f"or add {unit(need)}", f"FUEL {-spare:.1f} LAPS SHORT\nCOAST OR ADD")
            return ("short", f"Fuel: {left:.1f} laps left, {to_go:.1f} to go. Add {unit(need)}",
                    f"FUEL ADD {unit(need).upper()}")
        if spare < self.margin:
            return ("tight", f"Fuel on target, {max(spare, 0.0):.1f} laps spare. No lifting needed",
                    f"FUEL ON TARGET +{max(spare, 0.0):.1f}")
        return ("ok", f"Fuel to the finish, {spare:.1f} laps spare", f"FUEL OK  +{spare:.1f} LAPS")
