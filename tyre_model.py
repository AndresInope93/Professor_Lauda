"""Tyre wear model for the iRacing coach.

iRacing only reports tyre wear when the car is in the pit stall. This model estimates it live,
60 times a second, from channels that are live:
  Speed, LatAccel, LongAccel, Brake, dcBrakeBias and the four shock deflections.

How it works
  Each tick, the load on each tyre is estimated from its shock deflection (relative to its own
  running median), the force each tyre has to make from the accelerations (braking split by the
  brake bias, drive on the rears, drag added back), and the tyre "works" by
      force^2 / load x speed x dt          (friction energy, brush-model shape)
  Wear on a set follows the energy: used % = k x energy ^ p. k is per tyre (LF, RF, LR, RR) times a
  factor per track, a factor per tyre at that track (Monza wears the left side twice as fast) and
  a factor for wet tyres. p is fitted too: close to 1, so wear is nearly even from lap to lap.
  (Until rev 5.3 p never left its first guess of 0.67, and the race wear per lap came out far too low.)

New sets
  iRacing keeps showing the wear of the old set until the next stop. The tyre distance counter
  (LFodometer) goes back to zero on a new set, so that is what starts a set at 100%.

Feedback
  The model is fitted on the wear % that iRacing writes into the .ibt files when you stop in the
  pit stall. Run this file after a session (the coach also does it when it closes):
      python tyre_model.py            scan new .ibt files, refit, print the fit
      python tyre_model.py --all      rescan every file
  Fitted values go to cars/<car>_tyre_model.json. Stints found are cached in
  cars/<car>_tyre_stints.json, so each file is read once.
"""
import argparse
import json
import math
import statistics
import sys
from datetime import datetime
from pathlib import Path

CORNERS = ("LF", "RF", "LR", "RR")
FRONT_SHARE = 0.47        # static weight on the front axle (BMW M4 GT3 is close to 47/53)
DRAG_G = 9.6e-4           # drag deceleration in g per (m/s)^2: about 0.55 g at 270 km/h
G = 9.81
LOAD_EXP = 0.0           # extra weight for load above static
LAT_K = 0.6              # share of a side's load moved per g of lateral acceleration
LON_K = 0.16             # share of an axle's load moved per g of braking or acceleration
ENERGY_VERSION = 3       # bump when the energy formula changes: cached stints are read again
# per car (front weight share, drag in g per (m/s)^2); cars/<car>.json "tyre" overrides.
# Only the BMW's are measured; the others are estimates until their model is fitted.
TYRE_CONSTANTS = {"bmwm4gt3": (0.47, 9.6e-4),
                  "fordmustanggt3": (0.47, 9.6e-4),    # assumed: front-engined GT3 like the BMW
                  "radicalsr10": (0.42, 9.6e-4)}       # assumed: mid-engined prototype


def car_constants(folder, car_key):
    """(front share, drag) for this car: cars/<car>.json "tyre" first, then the built-in table."""
    fs, dg = TYRE_CONSTANTS.get(car_key, (FRONT_SHARE, DRAG_G))
    try:
        notes = json.loads((Path(folder) / f"{car_key}.json").read_text(encoding="utf-8")).get("tyre", {})
        fs, dg = float(notes.get("front_share", fs)), float(notes.get("drag_g", dg))
    except Exception:
        pass
    return fs, dg
TELEMETRY_DIR = Path.home() / "Documents" / "iRacing" / "telemetry"
WEAR_CHANNELS = [f"{c}wear{s}" for c in CORNERS for s in "LMR"]
INPUTS = ["Speed", "LatAccel", "LongAccel", "Brake", "dcBrakeBias", "OnPitRoad",
          "WeatherDeclaredWet", "PlayerTireCompound", "LFodometer"] + [f"{c}shockDefl" for c in CORNERS]


# ------------------------------------------------------------------ energy, live and offline

class WearEnergy:
    """Friction-energy proxy per tyre, accumulated tick by tick. The same code runs live in the
    coach and on .ibt files for the fit, so both see exactly the same numbers."""

    def __init__(self, consts=None):
        self.front_share, self.drag_g = consts or (FRONT_SHARE, DRAG_G)
        self.samples = {c: [] for c in CORNERS}
        self.static = None
        self.ticks = 0
        self.steady = 0
        self.E = {c: 0.0 for c in CORNERS}

    def take(self):
        """Energy since the last take, per tyre, and start counting again."""
        out, self.E = self.E, {c: 0.0 for c in CORNERS}
        return out

    def update(self, speed, lat, lon, brake, bias, defl, dt=1.0 / 60):
        if speed is None or speed < 3:
            return
        self.ticks += 1
        fsh = self.front_share
        share = {"LF": fsh / 2, "RF": fsh / 2, "LR": (1 - fsh) / 2, "RR": (1 - fsh) / 2}
        # load per tyre from weight transfer: lateral (iRacing LatAccel < 0 loads the left side)
        # and longitudinal (braking loads the front). The shock deflections move too little to
        # show it (the anti-roll bars carry much of the transfer), so they are not used for load.
        lat_g, lon_g = (lat or 0.0) / G, (lon or 0.0) / G
        fz = {}
        for c in CORNERS:
            side = -1.0 if c[0] == "L" else 1.0
            axle = 1.0 if c[1] == "F" else -1.0
            fz[c] = max(0.05, share[c] * (1 + side * LAT_K * lat_g) * (1 - axle * LON_K * lon_g))
        total = sum(fz.values())
        ay = abs(lat or 0.0) / G
        ax = (lon or 0.0) / G + self.drag_g * speed * speed / G    # force the tyres make, drag added back
        front, rear = fz["LF"] + fz["RF"], fz["LR"] + fz["RR"]
        fx = {c: 0.0 for c in CORNERS}
        if (brake or 0.0) > 0.05 and ax < 0:
            b = (bias or 50.0) / 100.0
            for c in ("LF", "RF"):
                fx[c] = -ax * b * fz[c] / front
            for c in ("LR", "RR"):
                fx[c] = -ax * (1 - b) * fz[c] / rear
        else:
            for c in ("LR", "RR"):                   # drive (or engine braking) on the rears
                fx[c] = abs(ax) * fz[c] / rear
        for c in CORNERS:
            fy = ay * fz[c] / total
            # a more loaded tyre works harder than its share of the force alone says
            self.E[c] += (fx[c] ** 2 + fy ** 2) / fz[c] * speed * dt * (fz[c] / share[c]) ** LOAD_EXP


# ------------------------------------------------------------------ the model

P_PRIOR, P_WEIGHT = 0.9, 9.0      # p is pulled towards 0.9 when there are few stints
P_RANGE = (0.7, 1.1)
DEFAULT = {"p": 0.9, "k": {"LF": 0.00115, "RF": 0.00125, "LR": 0.00043, "RR": 0.00041},
           "track": {}, "tyre": {}, "track_default": 1.0, "wet": 0.7, "stints": 0, "mae": None}
NEXT_FILE_S = 180.0       # the next file must start this soon after for its wear to be of the same set
NEW_SET_M = 150.0         # tyre distance under this at the start: a set that has not been driven yet


def load_model(folder, car_key):
    try:
        model = json.loads((folder / f"{car_key}_tyre_model.json").read_text(encoding="utf-8"))
        if model.get("energy") != ENERGY_VERSION:         # numbers from before rev 6.0: far too low per lap
            return json.loads(json.dumps(DEFAULT))
        for key, value in DEFAULT.items():
            model.setdefault(key, value)
        return model
    except Exception:
        return json.loads(json.dumps(DEFAULT))


def factor(model, track, wet):
    f = model["track"].get(track)
    known = f is not None
    if f is None:
        f = model.get("track_default", 1.0)
    return f * (model.get("wet", 1.0) if wet else 1.0), known


def tyre_factor(model, track, c):
    """How much faster than usual this tyre wears at this track (1.0 = as the car's average)."""
    return model.get("tyre", {}).get(track, {}).get(c, 1.0)


def used_after(k, p, used0, energy):
    """Wear used (percent) on a set that had used0 percent used and then took this much energy."""
    x0 = (used0 / k) ** (1.0 / p) if used0 > 0 else 0.0
    return k * (x0 + energy) ** p


class WearLive:
    """Live estimate of the wear left on each tyre, in percent, for the coach."""

    def __init__(self, model, track, wet=False, consts=None):
        self.model, self.track = model, track
        self.energy = WearEnergy(consts)
        self.set_wet(wet)
        self.anchor({c: 100.0 for c in CORNERS})
        self.laps = []           # per lap: {tyre: energy}
        self.lap_E = {c: 0.0 for c in CORNERS}

    def set_wet(self, wet):
        self.wet = wet
        self.scale, self.calibrated = factor(self.model, self.track, wet)

    def k(self, c):
        return self.model["k"][c] * self.scale * tyre_factor(self.model, self.track, c)

    def new_set(self):
        self.anchor({c: 100.0 for c in CORNERS})

    def learn(self, read_left):
        """A wear read on the set in use: move this track's factors towards it, more when the set
        was used more. Returns {tyre: read / model} or None when there is too little wear to judge.
        Kept in the model (the caller saves it); the refit from the .ibt files replaces it later."""
        pred = self.left()
        used_pred = {c: 100.0 - pred[c] - self.used0[c] for c in CORNERS}
        used_read = {c: 100.0 - read_left[c] - self.used0[c] for c in CORNERS}
        if min(used_pred.values()) < 0.2 or min(used_read.values()) < 0.2 or max(used_read.values()) < 0.8:
            return None
        ratios = {c: min(4.0, max(0.25, used_read[c] / used_pred[c])) for c in CORNERS}
        n = 0.0 if not self.calibrated else 1.5          # a known track moves less from one read
        weight = max(used_read.values()) / (max(used_read.values()) + n)
        table = self.model.setdefault("tyre", {}).setdefault(self.track, {c: 1.0 for c in CORNERS})
        for c in CORNERS:
            table[c] = round(table.get(c, 1.0) * ratios[c] ** weight, 4)
        if not self.calibrated:
            self.model["track"][self.track] = self.model.get("track_default", 1.0)
            self.calibrated = True
        return ratios

    def anchor(self, left):
        """Known wear (percent left per tyre), e.g. read in the stall: start counting from it."""
        self.used0 = {c: max(0.0, 100.0 - left[c]) for c in CORNERS}
        self.set_E = {c: 0.0 for c in CORNERS}
        self.laps = []

    def tick(self, speed, lat, lon, brake, bias, defl):
        self.energy.update(speed, lat, lon, brake, bias, defl)
        got = self.energy.take()
        for c in CORNERS:
            self.set_E[c] += got[c]
            self.lap_E[c] += got[c]

    def line(self, clean=True):
        self.laps.append(dict(E=self.lap_E, clean=clean))
        self.laps = self.laps[-60:]
        self.lap_E = {c: 0.0 for c in CORNERS}

    def left(self):
        p = self.model["p"]
        return {c: max(0.0, 100.0 - used_after(self.k(c), p, self.used0[c], self.set_E[c])) for c in CORNERS}

    def per_lap(self):
        """Wear per lap now, per tyre, from the median energy of the last 3 laps."""
        recent = [l["E"] for l in self.laps[-3:]]
        if not recent:
            return None
        p, out = self.model["p"], {}
        for c in CORNERS:
            e = statistics.median(l[c] for l in recent)
            now = used_after(self.k(c), p, self.used0[c], self.set_E[c])
            out[c] = used_after(self.k(c), p, self.used0[c], self.set_E[c] + e) - now
        return out

    def ratio(self):
        """(worst tyre, energy of the last 2 laps over laps 2-6 on this set), or None."""
        base = [l["E"] for l in self.laps[1:6] if l["clean"]]
        last = [l["E"] for l in self.laps[-2:]]
        if len(self.laps) < 8 or len(base) < 3 or len(last) < 2:
            return None
        worst = None
        for c in CORNERS:
            b = statistics.median(l[c] for l in base)
            if b <= 0:
                continue
            r = min(l[c] for l in last) / b              # both of the last two laps
            if worst is None or r > worst[1]:
                worst = (c, r)
        return worst


NAMES = {"LF": "front left", "RF": "front right", "LR": "rear left", "RR": "rear right"}


# ------------------------------------------------------------------ stints from .ibt files

def _file_info(path):
    """(car key, track key) from '<car>_<track> YYYY-MM-DD HH-MM-SS.ibt'."""
    stem = path.stem
    head = stem.rsplit(" ", 2)[0]
    car, _, track = head.partition("_")
    return car, track


def stints_in_file(path, irsdk, consts=None):
    ibt = irsdk.IBT()
    ibt.open(str(path))
    names = set(ibt.var_headers_names or [])
    if not set(WEAR_CHANNELS) <= names:
        return []
    get = lambda n: [(v[-1] if isinstance(v, list) else v) for v in ibt.get_all(n)] if n in names else None
    ch = {n: get(n) for n in WEAR_CHANNELS + INPUTS}
    n = len(ch["Speed"])
    if n < 600:
        return []
    car, track = _file_info(path)
    left = lambda k: [round(sum(ch[f"{c}wear{s}"][k] for s in "LMR") / 3 * 100, 3) for c in CORNERS]
    odo = ch["LFodometer"]
    fresh = [100.0] * 4
    energy = WearEnergy(consts)
    # the wear shown at the start belongs to the last set when the tyre distance is still zero
    start = fresh if odo and odo[0] < NEW_SET_M else left(0)
    shown0 = left(0)
    stints, E, km, wet_ticks, ticks, t0 = [], {c: 0.0 for c in CORNERS}, 0.0, 0, 0, 0
    last_change = last_new = -999
    for k in range(1, n):
        if odo and odo[k] < odo[k - 1] - 50:                # a new set was fitted
            last_new = k
        changed = any(ch[w][k] != ch[w][k - 1] for w in WEAR_CHANNELS)
        if changed:
            last_change = k
        if last_change == k - 30:                        # a read settled 0.5 s ago
            now = left(k)
            used = [start[j] - now[j] for j in range(4)]
            if all(u > 0.01 for u in used):
                stints.append(dict(file=path.name, car=car, track=track, start=start, end=now, E=E,
                                   km=round(km, 3), wet=wet_ticks > ticks / 2, ticks=k - t0))
            start = fresh if last_change - 60 <= last_new <= k else now
            E, km, wet_ticks, ticks, t0 = {c: 0.0 for c in CORNERS}, 0.0, 0, 0, k
            continue
        if last_new == k - 61 and last_change < last_new - 1:   # new set, no read of the old one
            start, E, km, wet_ticks, ticks, t0 = fresh, {c: 0.0 for c in CORNERS}, 0.0, 0, 0, k
        v = ch["Speed"][k]
        defl = {c: ch[f"{c}shockDefl"][k] for c in CORNERS} if ch["LFshockDefl"] else None
        energy.update(v, ch["LatAccel"][k], ch["LongAccel"][k], ch["Brake"][k],
                      ch["dcBrakeBias"][k] if ch["dcBrakeBias"] else 50.0, defl)
        got = energy.take()
        for c in CORNERS:
            E[c] += got[c]
        if v and v > 3:
            km += v / 60.0 / 1000.0
            ticks += 1
            wet = (ch["PlayerTireCompound"] and ch["PlayerTireCompound"][k]) or \
                  (ch["WeatherDeclaredWet"] and ch["WeatherDeclaredWet"][k])
            wet_ticks += 1 if wet else 0
    # driving after the last read is closed by the wear shown at the start of the next file
    if km > 0.3:
        stints.append(dict(file=path.name, car=car, track=track, start=start, end=None, E=E,
                           km=round(km, 3), wet=wet_ticks > ticks / 2, ticks=n - t0,
                           first_read=shown0, shown=left(n - 1), length=n))
    else:
        stints.append(dict(file=path.name, car=car, track=track, open=False,
                           first_read=shown0, shown=left(n - 1), length=n))
    return stints


def scan(folder, car_key, rescan=False, telemetry=TELEMETRY_DIR, log=print):
    """Read new .ibt files for this car, keep their stints in the cache. Returns the cache."""
    cache_path = folder / f"{car_key}_tyre_stints.json"
    try:
        cache = {} if rescan else json.loads(cache_path.read_text(encoding="utf-8"))
    except Exception:
        cache = {}
    consts = car_constants(folder, car_key)
    # the BMW keeps the plain version number, so its cache is not read again
    version = ENERGY_VERSION if consts == (FRONT_SHARE, DRAG_G) else f"{ENERGY_VERSION}-{consts[0]}-{consts[1]}"
    if cache.get("_version") != version:
        cache = {}
    cache["_version"] = version
    try:
        import irsdk
    except Exception:
        log("pyirsdk not installed: cannot read .ibt files")
        return cache
    files = sorted(telemetry.glob(f"{car_key}_*.ibt"), key=lambda p: p.name)
    new = 0
    if len(cache) == 1:
        log("Tyre model: reading all telemetry files once (about a second each)...")
    import time as _time
    for path in files:
        if path.name in cache:
            continue
        try:
            if _time.time() - path.stat().st_mtime < 120:   # still being written: next time
                continue
        except Exception:
            continue
        try:
            cache[path.name] = stints_in_file(path, irsdk, consts)
            new += 1
        except Exception as exc:
            cache[path.name] = []
            log(f"  {path.name}: {exc}")
    if new:
        folder.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache), encoding="utf-8")
    log(f"Tyre model: {new} new telemetry file(s) read, {len(cache) - 1} in the cache")
    return cache


def _gap_s(name, length, following):
    """Seconds between the end of one .ibt file and the start of the next, from their names."""
    try:
        when = lambda n: datetime.strptime(" ".join(n[:-4].rsplit(" ", 2)[1:]), "%Y-%m-%d %H-%M-%S")
        return (when(following) - when(name)).total_seconds() - (length or 0) / 60.0
    except Exception:
        return 1e9


def data_points(cache):
    """Stints with a measured wear read at both ends. A stint left open at the end of one file is
    closed by the wear shown at the start of the next file on the same car and track, when it
    changed since (iRacing updates it when you leave the car)."""
    names = sorted(n for n in cache if not n.startswith("_"))
    points = []
    for i, name in enumerate(names):
        for s in cache[name]:
            if "E" not in s:
                continue
            if s.get("end") is not None:
                points.append(s)
            elif i + 1 < len(names):
                nxt = cache[names[i + 1]]
                read = nxt[0].get("first_read") if nxt else None
                if not read:
                    continue
                shown = cache[name][-1].get("shown")
                stale = shown is not None and max(abs(a - b) for a, b in zip(read, shown)) < 0.002
                # only the very next session: a file missing in between would pair the wrong sets
                near = _gap_s(name, cache[name][-1].get("length"), names[i + 1]) < NEXT_FILE_S
                if nxt[0].get("track") == s["track"] and not stale and near and \
                        all(s["start"][j] - read[j] > 0.01 for j in range(4)):
                    points.append(dict(s, end=read))
    # a stint shorter than 300 m, or with no energy, says nothing
    points = [p for p in points if p["km"] >= 0.3 and all(p["E"][c] > 0 for c in CORNERS)]
    # a read that belongs to another set shows as wear far from the other stints at that track
    rate = lambda p: sum(p["start"][j] - p["end"][j] for j in range(4)) / p["km"]
    out = []
    for p in points:
        same = [rate(q) for q in points if q["track"] == p["track"] and q["wet"] == p["wet"]]
        middle = statistics.median(same)
        if len(same) < 3 or middle / 2.5 <= rate(p) <= middle * 2.5:
            out.append(p)
    return out


# ------------------------------------------------------------------ fitting (pure Python)

def _predict(params, s, c):
    k = params["k"][c] * params["track"].get(s["track"], 1.0) * tyre_factor(params, s["track"], c) \
        * (params["wet"] if s["wet"] else 1.0)
    p = params["p"]
    used0 = max(0.0, 100.0 - s["start"][CORNERS.index(c)])
    return used_after(k, p, used0, s["E"][c]) - used0


def _error(params, points):
    err = 0.0
    for s in points:
        for j, c in enumerate(CORNERS):
            err += (_predict(params, s, c) - (s["start"][j] - s["end"][j])) ** 2
    return err


def _golden(f, lo, hi, steps=40):
    g = (math.sqrt(5) - 1) / 2
    a, b = lo, hi
    c, d = b - g * (b - a), a + g * (b - a)
    fc, fd = f(c), f(d)
    for _ in range(steps):
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - g * (b - a)
            fc = f(c)
        else:
            a, c, fc = c, d, fd
            d = a + g * (b - a)
            fd = f(d)
    return (a + b) / 2


def _fit_at(p, dry):
    """k per tyre and a factor per track for one value of p. With x = used ^ (1/p) the model is
    linear (x_end - x_start = K x energy), so this is exact and quick."""
    q = 1.0 / p
    rows = []
    for s in dry:
        for j, c in enumerate(CORNERS):
            u0, u1 = max(0.0, 100.0 - s["start"][j]), max(1e-6, 100.0 - s["end"][j])
            slope = p * u1 ** (1.0 - q)                      # back to percent, for the weights
            rows.append((s["track"], c, s["E"][c] * slope, (u1 ** q - u0 ** q) * slope))
    tracks = {}
    for s in dry:
        tracks[s["track"]] = tracks.get(s["track"], 0) + 1
    base = max(tracks, key=tracks.get)
    T, K = {t: 1.0 for t in tracks}, {}
    for _ in range(30):
        for c in CORNERS:
            num = sum(T[t] * x * y for t, cc, x, y in rows if cc == c)
            den = sum((T[t] * x) ** 2 for t, cc, x, y in rows if cc == c)
            K[c] = max(num / den, 1e-12)
        for t in tracks:
            num = sum(K[c] * x * y for tt, c, x, y in rows if tt == t)
            den = sum((K[c] * x) ** 2 for tt, c, x, y in rows if tt == t)
            T[t] = max(num / den, 1e-6)
        scale = T[base]
        T = {t: v / scale for t, v in T.items()}
    # each tyre at each track: the ratio seen there, held back towards 1 when there are few stints
    G = {}
    for t, count in tracks.items():
        G[t] = {}
        for c in CORNERS:
            num = sum(T[t] * K[c] * x * y for tt, cc, x, y in rows if tt == t and cc == c)
            den = sum((T[t] * K[c] * x) ** 2 for tt, cc, x, y in rows if tt == t and cc == c)
            ratio = min(4.0, max(0.25, num / den)) if den > 0 else 1.0
            G[t][c] = ratio ** (p * count / (count + 1.0))
    return base, {c: K[c] ** p for c in CORNERS}, {t: v ** p for t, v in T.items()}, G


def fit(points, start=None):
    """k per tyre, p, a factor per track (the track with the most stints is 1.0), a factor per tyre
    at each track, and one factor for wet tyres."""
    params = json.loads(json.dumps(start or DEFAULT))
    dry, wet = [s for s in points if not s["wet"]], [s for s in points if s["wet"]]
    if not dry:
        return params

    def use(p):
        base, k, track, tyre = _fit_at(p, dry)
        params.update(p=p, k=k, track=track, tyre=tyre, base_track=base)
        return _error(params, dry) + P_WEIGHT * (p - P_PRIOR) ** 2

    use(_golden(use, *P_RANGE, steps=18))
    for t in {s["track"] for s in wet} - set(params["track"]):
        params["track"][t] = 1.0                       # wet-only track: no surface factor yet
    if wet:
        def wet_error(x):
            params["wet"] = math.exp(x)
            return _error(params, wet)
        params["wet"] = math.exp(_golden(wet_error, -2, 1))
    known = [params["track"][t] for t in {s["track"] for s in dry}]
    params["track_default"] = math.exp(sum(math.log(f) for f in known) / len(known))
    return params


def leave_one_out(points, params):
    """Mean absolute error (percentage points per tyre per stint) predicting each stint
    from a fit on the others; only for stints on tracks with other stints."""
    errs = []
    dry = [s for s in points if not s["wet"]]
    for i, s in enumerate(dry):
        rest = dry[:i] + dry[i + 1:]
        if not any(r["track"] == s["track"] for r in rest):
            continue
        p = fit(rest)
        errs += [abs(_predict(p, s, c) - (s["start"][j] - s["end"][j])) for j, c in enumerate(CORNERS)]
    return statistics.mean(errs) if errs else None


def update(folder, car_key, rescan=False, telemetry=TELEMETRY_DIR, log=print, check=True):
    cache = scan(folder, car_key, rescan, telemetry, log)
    points = data_points(cache)
    old = load_model(folder, car_key)
    if len(points) < 3:
        log(f"Tyre model: {len(points)} stints with wear reads, not enough to fit (need 3)")
        return old
    if len(points) == old.get("stints") and not rescan and old.get("energy") == ENERGY_VERSION:
        log(f"Tyre model: no new wear reads ({len(points)} stints)")
        return old
    params = fit(points)
    params["stints"], params["energy"] = len(points), ENERGY_VERSION
    params["mae"] = leave_one_out(points, params) if check else old.get("mae")
    params["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    (folder / f"{car_key}_tyre_model.json").write_text(json.dumps(params, indent=1), encoding="utf-8")
    log(f"Tyre model refit on {len(points)} stints: p {params['p']:.2f}, "
        f"tracks {', '.join(f'{t} x{f:.2f}' for t, f in params['track'].items())}, wet x{params['wet']:.2f}"
        + (f", accuracy about +/-{params['mae']:.2f} % per tyre per stint" if params["mae"] else ""))
    return params


def upgrade(folder, log=print, telemetry=TELEMETRY_DIR):
    """Once after an update that changes the energy or the stints (rev 6.0): read the telemetry
    files again for every car with a wear model, before the coach connects."""
    done = []
    for path in sorted(Path(folder).glob("*_tyre_stints.json")):
        car_key = path.name[:-len("_tyre_stints.json")]
        try:
            version = json.loads(path.read_text(encoding="utf-8")).get("_version")
            if str(version).split("-")[0] == str(ENERGY_VERSION):
                continue
            if not any(Path(telemetry).glob(f"{car_key}_*.ibt")):
                continue
            log(f"Tyre model: one-time update for {car_key}, reading its telemetry files (1 to 3 minutes)...")
            update(Path(folder), car_key, telemetry=telemetry, log=log)
            done.append(car_key)
        except Exception as exc:
            log(f"Tyre model: update for {car_key} failed ({exc})")
    return done


def main():
    ap = argparse.ArgumentParser(description="Fit the tyre wear model from .ibt wear reads")
    ap.add_argument("--car", default="bmwm4gt3")
    ap.add_argument("--all", action="store_true", help="read every .ibt again")
    ap.add_argument("--telemetry", default=str(TELEMETRY_DIR))
    a = ap.parse_args()
    folder = Path(__file__).resolve().parent / "cars"
    params = update(folder, a.car, a.all, Path(a.telemetry))
    points = data_points(json.loads((folder / f"{a.car}_tyre_stints.json").read_text(encoding="utf-8")))
    print(f"\n{'stint':<52}{'km':>6}  measured used % (LF RF LR RR)      model")
    for s in points:
        meas = " ".join(f"{s['start'][j] - s['end'][j]:5.2f}" for j in range(4))
        pred = " ".join(f"{_predict(params, s, c):5.2f}" for c in CORNERS)
        print(f"{s['file'][:50]:<52}{s['km']:6.1f}  {meas}    {pred}{'  wet' if s['wet'] else ''}")


if __name__ == "__main__":
    main()
