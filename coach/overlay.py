"""overlay: from coach_rev4.6.py (rev 5.0 split)."""
from .base import *  # noqa: F401,F403
from .textfmt import display_lap_time


class Overlay:
    """One small always-on-top panel. It shows the agent state with level and
    volume; when the agent says something it shows that message instead, then
    goes back."""

    BG, EDGE = "#101418", "#3a424a"
    FG, DIM = "#e8e8e8", "#7a828a"
    GREEN, RED, AMBER = "#35d06a", "#ff4d4d", "#ffb020"
    HOLD_S = 6.0            # how long a message stays after the voice stops
    GROW = 2.0              # while a cue is on screen the panel is this much wider, and as tall as the text
    KEEP = 3                # cues shown at once: the newest on top, the ones before it under it

    def __init__(self, settings, save, move=False):
        import tkinter as tk
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)    # use real screen pixels
        except Exception:
            pass
        self.settings, self.save, self.move = settings, save, move
        boxes = settings.setdefault("overlay", {})
        box = boxes.get("panel") or boxes.get("status") or DEFAULT_OVERLAY["panel"]
        boxes.clear()
        boxes["panel"] = [int(v) for v in box]
        x, y, w, h = boxes["panel"]
        self.root = tk.Tk()
        self.root.withdraw()
        self.alive = True
        self._shown = {}
        self._message = None        # (text, quiet) while a message is on screen
        self._message_until = 0.0
        self._stack = []            # recent cues still on screen, oldest first
        self._box = (x, y, w, h)    # the small panel; it grows from its bottom-right corner
        self._grown = None
        self._idle = ("COACH  WAITING", self.DIM, "")
        self._card = None           # (kind, data, until or None) a drawn panel: tyres, pit summary
        self._card_drawn = None
        self._strip = None          # race panel shown instead of the status text (rev 6.0)
        self.canvas = None

        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        try:
            win.attributes("-alpha", 0.88)
        except Exception:
            pass
        win.configure(bg=self.BG, highlightthickness=1, highlightbackground=self.EDGE)
        win.geometry(f"{w}x{h}+{x}+{y}")
        self.head = tk.Label(win, text="COACH  WAITING", fg=self.DIM, bg=self.BG,
                             font=("Segoe UI", 11, "bold"), anchor="w")
        self.head.pack(fill="x", padx=8, pady=(5, 0))
        self.body = tk.Label(win, text="", fg=self.FG, bg=self.BG, font=("Segoe UI", 10),
                             anchor="nw", justify="left", wraplength=w - 16)
        self.body.pack(fill="both", expand=True, padx=8, pady=(0, 4))
        self.older = tk.Label(win, text="", fg=self.DIM, bg=self.BG, font=("Segoe UI", 11),
                              anchor="nw", justify="left", wraplength=w - 16)
        self.win = win
        win.update_idletasks()
        if move:
            self.head.config(text="COACH  drag me", fg=self.AMBER)
            self.body.config(text="Then press Ctrl+C in the console.")
            grab = {}

            def press(event):
                grab["dx"], grab["dy"] = event.x_root - win.winfo_x(), event.y_root - win.winfo_y()

            def drag(event):
                if grab:
                    win.geometry(f"+{event.x_root - grab['dx']}+{event.y_root - grab['dy']}")

            def release(event):
                boxes["panel"] = [win.winfo_x(), win.winfo_y(), w, h]
                self.save()

            for widget in (win, self.head, self.body):
                widget.bind("<ButtonPress-1>", press)
                widget.bind("<B1-Motion>", drag)
                widget.bind("<ButtonRelease-1>", release)
        else:
            self._click_through(win)
        self.root.update()

    @staticmethod
    def _click_through(win):
        """Let mouse clicks pass through to the sim and never take focus."""
        try:
            import ctypes.wintypes as wt
            user32 = ctypes.windll.user32
            user32.GetParent.argtypes, user32.GetParent.restype = [wt.HWND], wt.HWND
            user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
            user32.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_long]
            hwnd = user32.GetParent(win.winfo_id())
            style = user32.GetWindowLongW(hwnd, -20)
            # layered | transparent to clicks | tool window | no activate
            user32.SetWindowLongW(hwnd, -20, style | 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000)
        except Exception:
            pass

    def _set(self, label, **options):
        if self._shown.get(label) != options:
            self._shown[label] = options
            label.config(**options)

    def status(self, connected, on_track, muted, level, volume, ref_text):
        if muted:
            head, colour = "COACH  MUTED", self.RED
        elif not connected:
            head, colour = "COACH  WAITING", self.DIM
        elif on_track:
            head, colour = "COACH  ON", self.GREEN
        else:
            head, colour = "COACH  READY", self.FG
        line = f"LEVEL {level}    VOL {volume}"
        if connected and ref_text:
            line += "\n" + ref_text
        self._idle = (head, colour, line)

    def show(self, text, quiet=False, control=False):
        self._message = (text, quiet)
        self._message_control = control
        self._message_until = time.perf_counter() + self.HOLD_S
        self._stack = (self._stack + [(text, quiet)])[-self.KEEP:]
        if control and self._card is not None and self._card[0] != "pit":
            self._card = None                  # another key: that answer replaces the tyre panel
        elif self._card is not None and self._card[0] == "lap" and not quiet \
                and time.perf_counter() - self._card_at > LAP_CARD_MIN_S:
            self._card = None                  # a cue on the way to a corner replaces the lap card

    def card(self, kind, data, hold_s=None):
        """Show a drawn panel instead of the text; hold_s None keeps it until clear_card."""
        self._card = (kind, data, None if hold_s is None else time.perf_counter() + hold_s)
        self._card_drawn = None
        self._card_at = time.perf_counter()

    def strip(self, data):
        """The race panel (lap, tyres, fuel) in place of the status text; None puts the text back."""
        if data != (self._strip[1] if self._strip else None):
            self._strip = None if data is None else ("race", data, None)

    def clear_card(self, kind=None):
        if self._card is not None and (kind is None or self._card[0] == kind):
            self._card = None

    def _card_on(self, card):
        import tkinter as tk
        import tkinter.font as tkfont
        if self.canvas is None:
            self.canvas = tk.Canvas(self.win, bg=self.BG, highlightthickness=0, bd=0)
            self.unit = tkfont.Font(root=self.root, family="Segoe UI", size=10).metrics("linespace")
        if self._card_drawn is card:
            return
        kind, data, _ = card
        for label in (self.head, self.body, self.older):
            label.pack_forget()
        self.canvas.pack(fill="both", expand=True)
        W, H = draw_card(self.canvas, self.unit, kind, data, self)
        x, y, w, h = self._box
        self.canvas.config(width=W, height=H)
        self.win.geometry(f"{W}x{H}+{x + w - W}+{y + h - H}")
        self._card_drawn = card
        self._grown = ("card", W, H)

    def _card_off(self):
        if self.canvas is None or self._card_drawn is None:
            return
        self.canvas.pack_forget()
        self.head.pack(fill="x", padx=8, pady=(5, 0))
        self.body.pack(fill="both", expand=True, padx=8, pady=(0, 4))
        self._shown = {}
        self._card_drawn = None
        x, y, w, h = self._box
        self.body.config(wraplength=w - 16)
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        self._grown = None

    def _resize(self, grown):
        """Grow the panel for cues (wider, as tall as the text), or put it back."""
        x, y, w, h = self._box
        if not grown:
            if self._grown is not None:
                self.older.pack_forget()
                self.body.config(wraplength=w - 16)
                self.win.geometry(f"{w}x{h}+{x}+{y}")
                self._grown = None
            return
        W = int(w * self.GROW)
        if self._grown is None:
            self.body.config(wraplength=W - 20)
            self.older.config(wraplength=W - 20)
            self.older.pack(fill="x", padx=8, pady=(0, 6))
        self.win.update_idletasks()
        H = max(h, self.head.winfo_reqheight() + self.body.winfo_reqheight()
                + (self.older.winfo_reqheight() if self.older.cget("text") else 0) + 16)
        if self._grown != (W, H):
            self.win.geometry(f"{W}x{H}+{x + w - W}+{y + h - H}")
            self._grown = (W, H)

    def tick(self, speaking=False):
        if not self.alive:
            return
        try:
            if not self.move:
                now = time.perf_counter()
                if self._message and speaking:
                    self._message_until = now + self.HOLD_S
                if self._message and now > self._message_until:
                    self._message = None
                    self._stack = []
                if self._card is not None and self._card[2] is not None and now > self._card[2]:
                    self._card = None
                key_answer = self._message is not None and getattr(self, "_message_control", False)
                if self._card is not None and not key_answer:
                    self._card_on(self._card)
                    self.root.update()
                    return
                if self._strip is not None and not self._message:
                    self._card_on(self._strip)
                    self.root.update()
                    return
                self._card_off()
                if self._message:
                    text, quiet = self._stack[-1]
                    self._set(self.head, text="RADIO  \u25cf" if speaking else "RADIO",
                              fg=self.AMBER if speaking else self.DIM)
                    self._set(self.body, text=text, fg=self.DIM if quiet else self.FG,
                              font=("Segoe UI", 14, "bold"))
                    before = "\n".join(t for t, _ in reversed(self._stack[:-1]))
                    self._set(self.older, text=before)
                    self._resize(True)
                else:
                    self._resize(False)
                    head, colour, line = self._idle
                    self._set(self.head, text=head, fg=colour)
                    self._set(self.body, text=line, fg=self.FG, font=("Segoe UI", 10))
            self.root.update()
        except Exception:
            self.alive = False

    def close(self):
        try:
            self.root.destroy()
        except Exception:
            pass


def wear_colour(left):
    for limit, colour in WEAR_COLOURS:
        if left >= limit:
            return colour
    return WEAR_COLOURS[-1][1]


def draw_card(canvas, u, kind, data, o):
    """Draw a panel on the canvas; returns its size. u is one text line in pixels."""
    canvas.delete("all")
    if kind == "tyres":
        return _draw_tyres(canvas, u, data, o)
    if kind == "race":
        return _draw_race(canvas, u, data, o)
    if kind == "lap":
        return _draw_lap(canvas, u, data, o)
    return _draw_pit(canvas, u, data, o)


def _draw_tyres(c, u, d, o):
    W, H = int(16 * u), int(14.6 * u)
    font = lambda size, bold=False: ("Segoe UI", size, "bold" if bold else "normal")
    state_name = {"ok": ("GRIP OK", o.GREEN), "pushing": ("PUSHING", o.AMBER),
                  "going_off": ("GOING OFF", o.RED), "wet": ("WET", o.FG),
                  "wait": ("TOO EARLY", o.DIM)}.get(d.get("state"), ("", o.DIM))
    c.create_rectangle(0, 0, W - 1, H - 1, outline=o.EDGE)
    c.create_text(0.5 * u, 0.6 * u, text="TYRES", anchor="w", fill=o.FG, font=font(12, True))
    c.create_text(4.4 * u, 0.6 * u, text=f"{d.get('age', 0)} laps on set", anchor="w", fill=o.DIM, font=font(9))
    c.create_text(W - 0.5 * u, 0.6 * u, text=state_name[0], anchor="e", fill=state_name[1], font=font(11, True))
    # car body between the tyres
    c.create_rectangle(4.6 * u, 1.9 * u, W - 4.6 * u, 11.3 * u, outline=o.EDGE, width=2)
    c.create_text(W / 2, 2.4 * u, text="FRONT", fill=o.DIM, font=font(8))
    left, rate, flag = d.get("left"), d.get("rate") or {}, d.get("flag")
    worst = min(left, key=left.get) if left and max(left.values()) - min(left.values()) >= 0.3 else None
    bw, bh = 4.0 * u, 4.4 * u
    spots = {"LF": (0.5 * u, 1.6 * u), "RF": (W - 0.5 * u - bw, 1.6 * u),
             "LR": (0.5 * u, 6.9 * u), "RR": (W - 0.5 * u - bw, 6.9 * u)}
    lo, hi = WEAR_SCALE
    for corner, (x, y) in spots.items():
        c.create_rectangle(x, y, x + bw, y + bh, fill="#1b2128", outline=o.EDGE, width=1)
        if left:
            v = left[corner]
            colour = wear_colour(v)
            frac = max(0.0, min(1.0, (v - lo) / (hi - lo)))
            c.create_rectangle(x + 3, y + bh - 3 - (bh - 6) * frac, x + bw - 3, y + bh - 3,
                               fill=WEAR_FILLS[colour], outline="")
            c.create_rectangle(x, y, x + bw, y + bh, outline=colour, width=1)
            c.create_text(x + bw / 2, y + 1.8 * u, text=f"{v:.1f}", fill=o.FG, font=font(14, True))
            if corner in rate:
                c.create_text(x + bw / 2, y + 2.9 * u, text=f"-{rate[corner]:.2f}/lap", fill=o.FG, font=font(8))
            if flag and corner in flag:
                c.create_text(x + bw / 2, y + 3.7 * u, text=f"at flag {flag[corner]:.0f}", fill=o.FG, font=font(8))
            if corner == worst:
                c.create_rectangle(x - 2, y - 2, x + bw + 2, y + bh + 2, outline=o.FG, width=2)
        else:
            c.create_text(x + bw / 2, y + bh / 2, text="--", fill=o.DIM, font=font(14, True))
        c.create_text(x + 0.25 * u, y + 0.45 * u, text=corner, anchor="w", fill=o.DIM, font=font(8, True))
    # bottom lines: grip, sliding, source of the wear numbers
    y = 12.1 * u
    grip = d.get("grip")
    if grip is not None:
        colour = o.GREEN if grip > -1.0 else (o.AMBER if grip > -2.0 else o.RED)
        c.create_text(0.5 * u, y, text=f"GRIP {grip:+.1f} km/h", anchor="w", fill=colour, font=font(10, True))
    else:
        c.create_text(0.5 * u, y, text="GRIP  after lap 8", anchor="w", fill=o.DIM, font=font(10, True))
    slide = d.get("slide")
    if slide is not None:
        ratio = d.get("ratio")
        colour = o.AMBER if (ratio and ratio >= 1.5) else o.FG
        c.create_text(W - 0.5 * u, y, anchor="e", fill=colour, font=font(10, True),
                      text=f"SLIDE {slide:.1f} s/lap" + (f" x{ratio:.1f}" if ratio else ""))
    if left:
        note = "measured in the pits" if d.get("measured") else (
            "estimate" + ("" if d.get("calibrated", True) else ", track not calibrated"))
    else:
        note = "no wear model for this car yet"
    c.create_text(0.5 * u, 13.4 * u, text=f"% left, {note}", anchor="w", fill=o.DIM, font=font(8))
    return W, H


def _draw_pit(c, u, d, o):
    font = lambda size, bold=False: ("Segoe UI", size, "bold" if bold else "normal")
    rows = []
    best, last = d.get("best"), d.get("last")
    if best is not None:
        vs = d.get("best_vs")
        rows.append(("BEST", f"{display_lap_time(best)[:-1]}" + (f" ({vs:+.2f})" if vs is not None else "")
                     + (f"    last {display_lap_time(last)[:-1]}" if last is not None else ""), o.FG))
    fix = d.get("fix")
    if fix:
        name, loss, cause = fix
        rows.append(("FIX", f"{name} +{loss:.2f}" + (f", {cause}" if cause else ""), o.AMBER))
    else:
        rows.append(("FIX", "nothing over 0.05 s a lap", o.GREEN))
    exits = d.get("offs") or []
    rows.append(("OFFS", ", ".join(f"{name} x{n}" for name, n in exits[:3]) if exits else "none",
                 o.RED if exits else o.GREEN))
    inc = d.get("incidents")
    if inc is not None:
        rows.append(("INC", f"{inc}x", o.GREEN if inc == 0 else (o.AMBER if inc <= 2 else o.RED)))
    if d.get("progress"):
        rows.append(("VS", d["progress"][0], _colour(o, d["progress"][1])))
    if d.get("fuel"):
        rows.append(("FUEL", d["fuel"], o.AMBER))
    if d.get("race_fuel"):
        rows.append(("RACE", d["race_fuel"], o.FG))
    left = d.get("left")
    W = int(21 * u)
    H = int((2.0 + 1.25 * len(rows) + (1.6 if left else 0.3)) * u)
    c.create_rectangle(0, 0, W - 1, H - 1, outline=o.EDGE)
    c.create_text(0.5 * u, 0.7 * u, text=d.get("title", "PIT"), anchor="w", fill=o.FG, font=font(12, True))
    c.create_text(W - 0.5 * u, 0.7 * u, text=f"{d.get('laps', 0)} laps", anchor="e", fill=o.DIM, font=font(10))
    y = 1.9 * u
    for key, text, colour in rows:
        c.create_text(0.5 * u, y, text=key, anchor="w", fill=o.DIM, font=font(9, True))
        c.create_text(3.2 * u, y, text=text[:44], anchor="w", fill=colour, font=font(11, True))
        y += 1.25 * u
    if left:
        x = 0.5 * u
        c.create_text(x, y + 0.1 * u, text="TYRES", anchor="w", fill=o.DIM, font=font(9, True))
        x = 3.2 * u
        for corner in ("LF", "RF", "LR", "RR"):
            v = left[corner]
            c.create_rectangle(x, y - 0.45 * u, x + 4.0 * u, y + 0.65 * u, fill=WEAR_FILLS[wear_colour(v)],
                               outline=wear_colour(v))
            c.create_text(x + 2.0 * u, y + 0.1 * u, text=f"{corner} {v:.0f}", fill=o.FG, font=font(10, True))
            x += 4.3 * u
    return W, H


def _colour(o, name):
    return {"good": o.GREEN, "warn": o.AMBER, "bad": o.RED, "plain": o.FG}.get(name, o.DIM)


def _draw_race(c, u, d, o):
    """The small race panel: lap and laps to go, tyre advice, fuel or stop plan."""
    font = lambda size, bold=False: ("Segoe UI", size, "bold" if bold else "normal")
    W, H = int(11.6 * u), int(4.9 * u)
    c.create_rectangle(0, 0, W - 1, H - 1, outline=o.EDGE)
    c.create_text(0.5 * u, 0.9 * u, text=d["lap"], anchor="w", fill=o.FG, font=font(12, True))
    c.create_text(W - 0.5 * u, 0.9 * u, text=d["left"], anchor="e", fill=o.FG, font=font(11, True))
    for y, key, (text, colour) in ((2.45 * u, "TYRES", d["tyres"]), (3.95 * u, "FUEL", d["fuel"])):
        if not text:
            continue
        c.create_rectangle(0.4 * u, y - 0.55 * u, 0.6 * u, y + 0.55 * u, fill=_colour(o, colour), outline="")
        if key == "TYRES":
            c.create_text(0.9 * u, y, text=key, anchor="w", fill=o.DIM, font=font(9, True))
            c.create_text(3.7 * u, y, text=text, anchor="w", fill=_colour(o, colour), font=font(11, True))
        else:
            c.create_text(0.9 * u, y, text=text, anchor="w", fill=_colour(o, colour), font=font(11, True))
    return W, H


def _draw_lap(c, u, d, o):
    """The lap that just ended: time, and each corner against the reference as a bar."""
    font = lambda size, bold=False: ("Segoe UI", size, "bold" if bold else "normal")
    rows = d["corners"]
    W, H = int(17 * u), int((3.4 + 1.15 * len(rows) + (1.4 if d.get("fix") else 0.0)) * u)
    c.create_rectangle(0, 0, W - 1, H - 1, outline=o.EDGE)
    c.create_text(0.5 * u, 0.9 * u, text=display_lap_time(d["time"]) if d.get("time") else f"LAP {d['lap']}",
                  anchor="w", fill=o.FG, font=font(14, True))
    if d.get("gap") is not None:
        gap = d["gap"]
        c.create_text(W - 0.5 * u, 0.9 * u, text=f"{gap:+.2f} s", anchor="e", font=font(13, True),
                      fill=o.GREEN if gap <= 0 else (o.AMBER if gap < 0.5 else o.RED))
    c.create_text(0.5 * u, 2.1 * u, text=d.get("against", ""), anchor="w", fill=o.DIM, font=font(8))
    c.create_text(W - 0.5 * u, 2.1 * u, text="not a clean lap" if d.get("dirty") else "", anchor="e",
                  fill=o.AMBER, font=font(8))
    middle, half = 9.6 * u, 3.6 * u
    y = 3.3 * u
    c.create_line(middle, y - 0.5 * u, middle, y + 1.15 * u * len(rows) - 0.6 * u, fill=o.EDGE)
    for name, delta in rows:
        worst = name == d.get("worst")
        c.create_text(0.5 * u, y, text=name[:15], anchor="w", fill=o.FG if worst else o.DIM, font=font(9, worst))
        if delta is None:
            c.create_text(middle + 0.3 * u, y, text="off", anchor="w", fill=o.RED, font=font(9, True))
        else:
            size = min(1.0, abs(delta) / LAP_CARD_FULL_S) * half
            colour = o.DIM if abs(delta) < 0.03 else (o.GREEN if delta < 0 else (o.AMBER if delta < 0.2 else o.RED))
            c.create_rectangle(middle if delta >= 0 else middle - size, y - 0.35 * u,
                               middle + size if delta >= 0 else middle, y + 0.35 * u, fill=colour, outline="")
            c.create_text(W - 0.5 * u, y, text=f"{delta:+.2f}", anchor="e", fill=colour, font=font(9, True))
        y += 1.15 * u
    if d.get("fix"):
        c.create_text(0.5 * u, y + 0.25 * u, text=d["fix"][:44], anchor="w", fill=o.AMBER, font=font(10, True))
    return W, H
