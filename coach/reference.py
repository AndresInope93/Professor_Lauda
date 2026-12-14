"""reference: from coach_rev4.6.py (rev 5.0 split)."""
from .base import *  # noqa: F401,F403


class LiveReference:
    """On a track with no reference file: records your laps, and after a few clean ones
    builds the reference the same way build_reference.py does, from your fastest lap.
    Corner names come from references/<track>_corners.txt if it exists (one name per line,
    in the order you brake for them; "Turns 3 to 5: Turn 3, Turn 5" also names the brake
    points inside one event), otherwise Corner 1, Corner 2, ... Names already in the
    track's file are kept when it is rebuilt."""

    def __init__(self, folder, car_key, track_key, track_length_m, laps_needed=AUTO_REF_LAPS, names_key=None):
        self.folder, self.car_key, self.track_key = folder, car_key, track_key
        self.names_key = names_key or track_key   # the wet reference uses the dry track's names
        self.track_length_m = track_length_m
        self.laps_needed = laps_needed
        self.clean_laps = 0
        self.all_laps = 0         # full laps driven, clean or not
        self.best = None          # (lap time, channel dict)
        self.built_time = None    # lap time the saved file was built from
        self.path = folder / f"{car_key}_{track_key}.json"
        self.interrupt()

    def interrupt(self):
        self.lap = None           # channel lists for the lap in progress
        self.prev = None
        self.dirty = False

    def spoil(self):
        self.dirty = True

    def update(self, t, pct, speed, throttle, brake, gear):
        """Feed every tick on track (not pit road). Returns True when a clean lap just finished."""
        finished = False
        if self.prev is not None:
            p_pct, p_t = self.prev
            step = (pct - p_pct) % 1.0
            if step > MAX_STEP_PCT:                       # reset or tow
                self.lap, self.dirty = None, False
            elif pct < p_pct - 0.5:                        # crossed the line
                if self.lap is not None:
                    self.all_laps += 1
                if self.lap is not None and not self.dirty:
                    gap = (1.0 - p_pct) + pct
                    t_line = p_t + ((1.0 - p_pct) / gap if gap > 0 else 0.0) * (t - p_t)
                    finished = self._finish(t_line)
                self.lap = {"SessionTime": [], "LapDistPct": [], "Speed": [], "Throttle": [],
                            "Brake": [], "Gear": [], "OnPitRoad": [], "_start": t}
                self.dirty = False
        self.prev = (pct, t)
        if self.lap is not None:
            for key, value in (("SessionTime", t), ("LapDistPct", pct), ("Speed", speed),
                               ("Throttle", throttle), ("Brake", brake), ("Gear", gear or 0),
                               ("OnPitRoad", False)):
                self.lap[key].append(value)
        return finished

    def _finish(self, t_line):
        lap = self.lap
        if len(lap["LapDistPct"]) < 300 or lap["LapDistPct"][0] > 0.01 or lap["LapDistPct"][-1] < 0.99:
            return False
        lap_time = t_line - lap["SessionTime"][0]
        if lap_time < 20:
            return False
        self.clean_laps += 1
        if self.best is None or lap_time < self.best[0]:
            self.best = (lap_time, lap)
        return True

    def ready(self):
        return self.built_time is None and self.best is not None and (
            self.clean_laps >= self.laps_needed
            or (self.clean_laps >= 1 and self.all_laps >= max(self.laps_needed, AUTO_REF_ANY_LAPS)))

    def better_than_built(self):
        return self.built_time is not None and self.best is not None and self.best[0] < self.built_time - 0.05

    def archive_old(self):
        """Copy the reference file to references/archive before it is first replaced (once per session)."""
        if getattr(self, "_archived", False) or not self.path.exists():
            return None
        try:
            old = json.loads(self.path.read_text(encoding="utf-8"))
            stamp = datetime.fromtimestamp(self.path.stat().st_mtime).strftime("%Y-%m-%d")
            lt = float(old.get("lap_time", 0))
            m = int(lt // 60)
            name = f"{self.car_key}_{self.track_key} {stamp} lap {m}-{lt - 60 * m:06.3f}".replace(".", "-") + ".json"
            dest = self.folder / "archive" / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists():
                dest.write_bytes(self.path.read_bytes())
            self._archived = True
            return dest
        except Exception:
            return None

    def build(self):
        """Write the reference file from the fastest clean lap; returns the reference dict."""
        import build_reference as br
        lap_time, lap = self.best
        n = len(lap["LapDistPct"])
        ref = br.resample(lap, 0, n, lap["SessionTime"][0])
        segments = br.build_segments(ref, lap_time)
        names = []
        names_file = self.folder / f"{self.names_key}_corners.txt"
        try:
            # blocks separated by a line of "---": the block with one name per braking event is used
            # (one track can be braked as 6 events by one driver and 5 by another); # starts a comment
            blocks, block = [], []
            for line in names_file.read_text(encoding="utf-8").splitlines():
                line = line.split("#")[0].strip()
                if line == "---":
                    blocks.append(block)
                    block = []
                elif line:
                    block.append(line)
            blocks.append(block)
            blocks = [b for b in blocks if b]
            events = sum(1 for seg in segments if seg.get("kind") != "straight")
            match = [b for b in blocks if len(b) == events]
            names = match[0] if match else (blocks[0] if len(blocks) == 1 else [])
        except Exception:
            pass
        old = []
        for source in (self.path, self.folder / f"{self.car_key}_{self.names_key}.json"):
            if source.exists():                           # keep names already given to this track
                try:
                    old = json.loads(source.read_text(encoding="utf-8"))["segments"]
                    break
                except Exception:
                    old = []
        number = 0
        for m, seg in enumerate(segments):
            if seg.get("kind") == "straight":
                seg["name"] = f"After {segments[m - 1]['name']}"
                continue
            kept = next((o for o in old if "apex_pct" in o and "apex_pct" in seg
                         and abs(o["apex_pct"] - seg["apex_pct"]) < 0.01), None)
            if kept:
                seg["name"] = kept["name"]
                if kept.get("brake_names"):
                    seg["brake_names"] = kept["brake_names"]
            elif number < len(names):
                # "Turns 3 to 5: Turn 3, Turn 5" names the event and each brake point in it
                name, _, brakes = names[number].partition(":")
                seg["name"] = name.strip()
                if brakes.strip():
                    seg["brake_names"] = [b.strip() for b in brakes.split(",") if b.strip()]
            number += 1
        out = {"track": self.track_key, "car": self.car_key, "track_length_m": self.track_length_m,
               "lap_time": round(lap_time, 3),
               "source": f"built live by the coach, {datetime.now():%Y-%m-%d %H:%M}",
               "grid": br.GRID, "segments": segments, **ref}
        self.folder.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(out), encoding="utf-8")
        self.built_time = lap_time
        return out


def load_reference(folder, car_key, track_key):
    path = folder / f"{car_key}_{track_key}.json"
    if not path.exists():
        return None, path
    reference = json.loads(path.read_text(encoding="utf-8"))
    segments = reference["segments"]
    for index, seg in enumerate(segments):                # straights are named after their corner
        if seg.get("kind") == "straight":
            seg["name"] = f"After {segments[index - 1]['name']}"
    return reference, path


def g61_track_match(display, name, config):
    """Garage 61 names a track "Name (Config)"; iRacing gives the name and config apart, and
    sometimes no config (Monza) or a longer one. Same name, and configs equal, one missing,
    or one containing the other."""
    base, _, rest = str(display).partition(" (")
    g_cfg = rest.rstrip(")").strip().lower()
    i_cfg = str(config or "").strip().lower()
    if base.strip().lower() != str(name).strip().lower():
        return 0
    if g_cfg == i_cfg:
        return 2                                       # exact
    if not g_cfg or not i_cfg or g_cfg in i_cfg or i_cfg in g_cfg:
        return 1
    return 0


def adopt_g61(folder, car_key, track_key, name, config):
    """Garage 61 laps imported before the coach knew this track's iRacing name: the first time
    you drive here, match them by track name and give them their proper file name."""
    adopted = []
    found = []
    for path in folder.glob(f"{car_key}_g61 *.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        score = g61_track_match(data.get("track_display", ""), name, config)
        if score:
            found.append((score, path, data))
    best = max((f[0] for f in found), default=0)
    for score, path, data in found:
        if score < best:
            continue                                   # an exact config match wins over a loose one
        suffix = "_pro" if path.stem.endswith("_pro") else ""
        target = folder / f"{car_key}_{track_key}{suffix}.json"
        if target.exists():
            continue                                   # yours already: keep it, leave the import
        data["track"] = track_key
        data.pop("pending_track_key", None)
        target.write_text(json.dumps(data), encoding="utf-8")
        try:
            path.unlink()
        except Exception:
            pass
        adopted.append(f"{target.name} ({data.get('source', 'Garage 61')})")
    return adopted
