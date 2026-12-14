"""textfmt: from coach_rev4.6.py (rev 5.0 split)."""
from .base import *  # noqa: F401,F403


def display_lap_time(seconds):
    minutes = int(seconds // 60)
    return f"{minutes}:{seconds - minutes * 60:06.3f}"


def spoken_lap_time(seconds):
    """Lap time as spoken at the line: seconds and thousandths, no minutes.
    119.459 -> '59.459'"""
    return f"{seconds % 60:.3f}"


def spoken_reference_time(seconds):
    """Fuller form for announcing which reference is in use: '1 59.5'."""
    tenths = int(round(seconds * 10))
    minutes, rest = divmod(tenths, 600)
    sec_text = f"{rest / 10:.1f}"
    if minutes == 0:
        return sec_text
    if rest < 100:
        sec_text = "oh " + sec_text
    return f"{minutes} {sec_text}"


def spoken_delta(name, delta, entry=None, exit_=None, cause=None, short=None):
    """'Turn 11, plus 0.3. Braked 12 meters early' when the cause is known;
    otherwise 'Turn 11, minus 0.2', and when entry and exit pull in opposite
    directions, 'Turn 11, minus 0.2. Entry plus 0.1, exit minus 0.3'."""
    word = lambda value: f"{'plus' if value > 0 else 'minus'} {abs(value):.1f}"
    if short:                                   # little room before the next corner: cause only
        return f"{name}, {short}"
    text = f"{name}, {word(delta)}"
    if cause:
        return f"{text}. {cause}"
    if entry is not None and exit_ is not None \
            and round(abs(entry), 1) >= 0.1 and round(abs(exit_), 1) >= 0.1 and entry * exit_ < 0:
        text += f". Entry {word(entry)}, exit {word(exit_)}"
    return text


def signed_gap(a, b):
    """Lap-position difference a - b, taking the short way round the lap."""
    return ((a - b + 0.5) % 1.0) - 0.5
