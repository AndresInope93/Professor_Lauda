"""strategy: what to say and show about fuel, the stop and the tyres in a race (rev 6.0).

Andres's rule (26 Dec): most races need no stop. Then the coach says "No stop needed" once and
nothing more about fuel, only tyre advice: push or ease. When the fuel does not reach the
finish (IMSA), it gives the plan: how much to add and between which laps to stop.
The coach decides from the fuel in the tank and the laps to go, not from the series name.
Pure logic, no iRacing calls: app.py feeds the numbers and says the lines.
"""
from .base import *  # noqa: F401,F403


def tyre_advice(tyres, wearm, wet=False, to_go=None):
    """dict(action, text, panel): action is "push", "ease", "wait" or "wet".
    Built on what is measured live: sliding, apex speeds against the first laps of the set, and
    how hard each tyre is worked. The wear estimate only names the tyre."""
    if wet:
        return dict(action="wet", text="", panel="WET")
    state = tyres.read()[0]
    if state == "going_off":
        return dict(action="ease", text="Tyres going off. Brake earlier, easy on the exits", panel="GOING OFF")
    last_laps = to_go is not None and to_go <= 3.0
    if state == "pushing" and not last_laps:
        return dict(action="ease", text="Rear tyres sliding. Easier on the exits", panel="EASE  REAR")
    worst = wearm.ratio() if wearm is not None else None
    if worst is not None and worst[1] >= WEAR_HARD_RATIO and not last_laps:
        corner = worst[0]
        side = "Front" if corner[1] == "F" else "Rear"
        name = f"{side} {'left' if corner[0] == 'L' else 'right'}"
        return dict(action="ease", panel=f"EASE  {corner}",
                    text=f"{name} working hard. " + ("Slower in, less steering" if side == "Front"
                                                     else "Easier on the exits"))
    if state == "wait":
        return dict(action="wait", text="", panel="--")
    return dict(action="push", text="Tyres good. Push", panel="PUSH")


class RaceStrategy:
    def __init__(self):
        self.reset()

    def reset(self):
        """A new race."""
        self.stops = 0
        self._stint()
        self.tyre_lap = None
        self.tyre_action = None
        self.ease_streak = 0
        self.data = None

    def _stint(self):
        self.told_ok = self.told_more = self.told_open = self.told_last = False
        self.plan_need = None         # litres in the last plan that was said
        self.save_lap = None
        self.short_streak = self.moved = 0

    def pitted(self):
        self.stops += 1
        self._stint()

    # ---------------------------------------------------------------- the numbers
    def plan(self, lap, fuel_l, to_go, more, rate, margin, tank):
        """What the fuel means for the race, at a line crossing (lap = the lap now starting) or
        during a lap. dict(state, spare, ...): ok, save (less than a lap short), stop."""
        left = fuel_l / rate
        spare = left - to_go
        out = dict(state="ok", spare=spare, more=more, to_go=to_go)
        if spare >= -0.05:
            return out
        if spare > -1.0:
            out.update(state="save", need=(to_go + (1 if more else 0) + margin) * rate - fuel_l)
            return out
        need = (to_go + (1 if more else 0) + margin) * rate - fuel_l
        full = tank if tank else 1e9
        # the stop works once what is needed fits in the tank next to what is still in it
        room_laps = full / rate - margin - (1 if more else 0)
        opens = max(0, math.ceil(to_go - room_laps - 1e-6))     # laps from now
        can = int(left - 0.1)                                   # full laps the fuel still covers
        first, last = lap + max(0, opens - 1), lap + max(0, can - 1)     # stop at the end of these laps
        out.update(state="stop", need=need, two=need > full, opens=opens, can=can,
                   first=min(first, last), last=last)
        return out

    # ---------------------------------------------------------------- what to say
    def at_line(self, lap, plan, tyre, words, pit_set=None):
        """Lines to say at this line crossing: [(text, kind)]. words(litres) -> "21.4 litres"."""
        out = []
        if plan is not None:
            text = self._fuel_line(lap, plan, words, pit_set)
            if text:
                out.append((text, "info"))
        text = self._tyre_line(lap, tyre, plan)
        if text:
            if out and len(out[0][0]) < 40:
                out[0] = (f"{out[0][0]}. {text}", "info")
            else:
                out.append((text, "info"))
        return out

    def _fuel_line(self, lap, p, words, pit_set):
        state = p["state"]
        if state == "ok":
            self.short_streak = 0
            if p["more"] and p["spare"] < 0.95 and not self.told_more:
                self.told_ok = self.told_more = True
                return (f"Fuel on target, {max(p['spare'], 0.0):.1f} laps spare. It could be one lap more, "
                        f"save a little")
            if self.told_ok:
                return None
            self.told_ok = True
            return "No stop needed" if self.stops == 0 else \
                f"Fuel to the finish, {max(p['spare'], 0.0):.1f} laps spare"
        self.short_streak += 1
        if state == "save":
            if self.short_streak < 2 and p["to_go"] > 3:         # one odd lap is not a shortage
                return None
            if self.save_lap is not None and lap - self.save_lap < 3:
                return None
            self.save_lap = lap
            self.told_ok = False
            return (f"Fuel: {-p['spare']:.1f} laps short. Lift and coast into the braking zones, "
                    f"or add {words(p['need'])}")
        menu = "" if pit_set is None else f". Pit menu is set to {words(pit_set)}"
        if p["can"] <= 1 and not self.told_last:
            self.told_last = self.told_open = True
            self.plan_need = p["need"]
            return "Pit this lap. " + ("Fill up" if p["two"] else f"Add {words(p['need'])}") + menu
        if self.plan_need is None:
            self.plan_need, self.told_open = p["need"], p["opens"] <= 1
            if p["two"]:
                return f"Two stops. Fill up at the first, by lap {p['last']}"
            when = f"in lap {p['last']}" if p["first"] == p["last"] else (
                f"by lap {p['last']}" if p["opens"] <= 1 else f"between lap {p['first']} and {p['last']}")
            return f"One stop. Add {words(p['need'])}. Pit {when}" \
                + (". It could be one lap more, that is included" if p["more"] else "") + menu
        if p["opens"] <= 1 and not self.told_open:
            self.told_open, self.plan_need = True, p["need"]
            return f"Pit window open. Add {words(p['need'])}, by lap {p['last']}" + menu
        moved = p["can"] > 1 and abs(p["need"] - self.plan_need) > PLAN_CHANGE * abs(p["need"]) + 1.0
        self.moved = self.moved + 1 if moved else 0
        if self.moved >= 2:                                      # two laps in a row, not one odd forecast
            self.plan_need, self.moved = p["need"], 0
            return f"Fuel plan changed. Add {words(p['need'])}"
        return None

    def _tyre_line(self, lap, tyre, plan):
        action = tyre["action"]
        if action in ("wait", "wet"):
            return None
        self.ease_streak = self.ease_streak + 1 if action == "ease" else 0
        if action == "ease" and self.ease_streak < 2:            # one lap is not a trend
            return None
        since = None if self.tyre_lap is None else lap - self.tyre_lap
        changed = self.tyre_action is not None and action != self.tyre_action
        left = math.ceil(plan["to_go"] - 0.01) if plan is not None else None
        final = left == 3 and since is not None and since >= 2
        if not (since is None or since >= TYRE_CALL_LAPS or (changed and since >= 2) or final):
            return None
        self.tyre_lap, self.tyre_action = lap, action
        return (f"Three laps left. {tyre['text']}" if final else tyre["text"])

    # ---------------------------------------------------------------- what to show
    def strip(self, lap, plan, tyre, words, finished=False):
        """The small race panel: dict(lap, left, tyres, fuel) with colours by state."""
        if finished:
            return dict(lap="FINISH", left="", tyres=("", "dim"), fuel=("", "dim"))
        left = ""
        fuel = ("FUEL  --", "dim")
        if plan is not None:
            left = f"{math.ceil(plan['to_go'] - 0.01)}{'+' if plan['more'] else ''} TO GO"
            if plan["state"] == "ok":
                fuel = ("NO STOP", "good") if self.stops == 0 and plan["spare"] >= 0.95 else \
                    (f"FUEL +{max(plan['spare'], 0.0):.1f} LAPS", "good")
            elif plan["state"] == "save":
                fuel = (f"SAVE FUEL  {plan['spare']:.1f}", "bad")
            elif plan["can"] <= 1:
                fuel = ("PIT NOW" + ("" if plan["two"] else f"  +{words(plan['need']).split()[0]}"), "bad")
            else:
                when = f"L{plan['last']}" if plan["first"] == plan["last"] else (
                    f"L{plan['first']}-{plan['last']}" if plan["opens"] > 1 else f"BY L{plan['last']}")
                fuel = (f"PIT {when}" + ("  FULL" if plan["two"] else f"  +{words(plan['need']).split()[0]}"), "warn")
        colour = {"push": "good", "ease": "warn", "wet": "plain"}.get(tyre["action"], "dim")
        if tyre["panel"] == "GOING OFF":
            colour = "bad"
        return dict(lap=f"LAP {lap}" if lap else "GRID", left=left, tyres=(tyre["panel"], colour), fuel=fuel)
