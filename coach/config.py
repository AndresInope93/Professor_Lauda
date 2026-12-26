"""config: from coach_rev4.6.py (rev 5.0 split)."""
from .base import *  # noqa: F401,F403


def car_profile(folder, car_key):
    """Built-in notes for this car merged with cars/<car>.json (the file wins)."""
    profile = dict(CAR_PROFILES.get(car_key, {}))
    try:
        profile.update(json.loads((folder / f"{car_key}.json").read_text(encoding="utf-8")))
    except Exception:
        pass
    return profile


def check_settings(settings):
    """Bad values in settings.json fall back to the default, with a line saying which (rev 5.0)."""
    for key, (kind, low, high) in SETTINGS_CHECKS.items():
        if key not in settings:
            continue
        value = settings[key]
        ok = isinstance(value, bool) if kind is bool else (
            isinstance(value, (int, float)) and not isinstance(value, bool)
            and (low is None or value >= low) and (high is None or value <= high))
        if not ok:
            fallback = DEFAULT_SETTINGS.get(key)
            print(f"settings.json: {key} = {value!r} is not valid"
                  + (f" ({low} to {high})" if low is not None else "")
                  + (f"; using {fallback!r}" if fallback is not None else "; ignored"))
            if fallback is None:
                settings.pop(key)
            else:
                settings[key] = fallback
    if settings.get("reference") not in ("best", "ideal", "pro", "session"):
        print(f"settings.json: reference = {settings.get('reference')!r} is not valid; using 'best'")
        settings["reference"] = "best"
    return settings


def write_car_file(folder, car_key, profile):
    """cars/<car>.json is the place for a car's notes: written once from what the coach knows (rev 5.0)."""
    path = folder / f"{car_key}.json"
    if path.exists():
        return False
    data = {k: v for k, v in profile.items()}
    data.setdefault("name", car_key)
    data.setdefault("apex_calls", True)
    data.setdefault("traffic_warnings", True)
    data.setdefault("slide_calls", True)
    try:
        folder.mkdir(exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return True
    except Exception:
        return False


def load_json(path, default):
    """Read a small settings file; create it with the defaults if missing."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {**default, **data} if path.name == "settings.json" else data
    except FileNotFoundError:
        save_json(path, default)
    except Exception as exc:
        print(f"{path.name} could not be read ({exc}); using defaults")
    return dict(default)


def save_json(path, data):
    try:
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception as exc:
        print(f"{path.name} could not be saved ({exc})")


def apply_level(timer, level):
    if timer is not None:
        _, timer.min_delta, timer.losses_only, _ = LEVELS[level]


def save_driver_settings(path, settings):
    """Save after a key press. What the launcher owns is taken from the file, so a setting changed there
    while the coach runs is not written over (rev 6.0)."""
    try:
        now = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        now = {}
    keep = {k: now[k] for k in ("fuel_margin_laps", "race_panel", "lap_card", "voice") if k in now}
    save_json(path, {**settings, **keep})
