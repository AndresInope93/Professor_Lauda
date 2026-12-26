"""
Professor Lauda - launcher
==========================

One window for the coach. It runs run_coach.py (or else the newest coach_rev*.py)
inside this window: no console window. What the coach prints appears in the live
log, in colour, and the cards at the top show car, track, lap, lap times and
incidents from the coach's event log.

  Start coach        downloads the newest version from GitHub first (when this folder
                     is a git clone of Professor_Lauda), then starts the coach
  Stop coach         asks the coach to stop and save its summary; Force stop after 25 s
  Mute               the coach's voice on and off (same as the keypad key)
  Replay session     pick .ibt files; the coach replays them in seconds (rev 5.0+) and
                     the summary opens in the Summary tab. Nothing in the folder changes.
  Move overlay       drag the panel, then press Done
  Live log filters   All, Voice, Laps, Incidents
  Summary tab        the summary of the last run, shown when the coach stops
  Settings tab       voice, Garage 61 import, folder, version history, updates

If the window is closed while the coach runs, it asks whether to stop the coach or
leave it running. Reopening the launcher finds a coach that is still running.

The modern look needs CustomTkinter (pip install customtkinter, or the Install
button in Settings). Without it the launcher works the same with plain widgets.
Open it by double-clicking this file or a shortcut to it (Windows Smart App Control
blocks a self-built .exe; Python itself is signed).
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

try:
    import customtkinter as ctk
except Exception:
    ctk = None

HERE = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
VOICES = ["en_GB-alan-medium", "en_US-ryan-high", "en_US-lessac-medium"]   # downloaded by Setup voice
SAMPLE = "Lesmo 2 exit. Wait for the wheel. Focus Rettifilo, braked 12 metres early, plus 0.3"
NO_WINDOW = 0x08000000
OUTPUT = HERE / "logs" / "coach_output.txt"
MAX_LOG_LINES = 6000

BG, PANEL, CARD, LINE = "#0f1317", "#161b21", "#1d242c", "#2a323c"
FG, DIM = "#e8eaed", "#8a939c"
BLUE, GREEN, AMBER, RED = "#5aa9ff", "#35d06a", "#ffb020", "#ff5a5a"
BLUE_D, GREEN_D, AMBER_D, RED_D = "#1d3550", "#173a25", "#40310f", "#4a1c1c"
UI_FONT = "Segoe UI" if os.name == "nt" else "DejaVu Sans"
MONO = "Consolas" if os.name == "nt" else "DejaVu Sans Mono"

# what each kind of log line looks like, and which filter shows it
KINDS = {"info": DIM, "lap": FG, "voice": BLUE, "warn": AMBER, "incident": RED, "error": RED}
FILTERS = {"All": set(KINDS), "Voice": {"voice", "warn"}, "Laps": {"lap"},
           "Incidents": {"incident", "warn", "error"}}
WARN_WORDS = ("Car ahead", ". Apex ", "Pit this lap", "Pit window", "One stop", "laps short", "Easier on the exits",
              "Slower in, less steering", "Tyres going off", "No brake in a slide", "Wait for the wheel", "locks", "off the track",
              "running wide", "Brake a touch earlier")


def python_exe():
    """The Python that runs the coach (python.exe, not pythonw.exe: the coach prints)."""
    if not getattr(sys, "frozen", False):
        exe = Path(sys.executable)
        if exe.name.lower() == "pythonw.exe":
            exe = exe.with_name("python.exe")
        return str(exe)
    return shutil.which("python") or shutil.which("py") or "python"


def revision():
    """REVISION from coach\\base.py, or None."""
    try:
        m = re.search(r'^REVISION = "([^"]+)"', (HERE / "coach" / "base.py").read_text(encoding="utf-8"), re.M)
        return f"rev {m.group(1)}" if m else None
    except Exception:
        return None


def newest_coach():
    if (HERE / "run_coach.py").exists():
        return HERE / "run_coach.py"
    found = []
    for path in HERE.glob("coach_rev*.py"):
        m = re.match(r"coach_rev(\d+)\.(\d+)", path.stem)
        if m:
            found.append(((int(m.group(1)), int(m.group(2))), path))
    return max(found)[1] if found else None


def load_settings():
    try:
        return json.loads((HERE / "settings.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_settings(changes):
    settings = load_settings()
    settings.update(changes)
    (HERE / "settings.json").write_text(json.dumps(settings, indent=2), encoding="utf-8")


def pid_alive(pid):
    """True while the process with this id runs."""
    if not pid:
        return False
    if os.name == "nt":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259           # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
    except OSError:
        return False
    try:                                   # an ended process nobody collected yet (Linux tests)
        return Path(f"/proc/{int(pid)}/stat").read_text().split()[2] != "Z"
    except OSError:
        return True


def kind_of(line):
    """Which colour and filter a line of coach output belongs to."""
    text = line.strip()
    if text.startswith("[voice]") or text.startswith("[muted]"):
        return "warn" if any(w in text for w in WARN_WORDS) else "voice"
    if re.match(r"(\[\w+\] )?Lap \d+:", text):
        return "lap"
    if "incident +" in text or text.startswith("track limits") or "Off track" in text:
        return "incident" if "incident" in text else "warn"
    if "Traceback" in text or "Error" in text or "error" in text or text.startswith("File \""):
        return "error"
    return "info"


def short_car(name):
    return re.sub(r"\s*\(.*?\)", "", name or "").strip()


def lap_text(seconds):
    if not seconds or seconds <= 0:
        return "-"
    m = int(seconds // 60)
    return f"{m}:{seconds - 60 * m:06.3f}" if m else f"{seconds:.3f}"


# ---------------------------------------------------------------------- widgets
class UI:
    """The same widgets with CustomTkinter (modern) or plain tkinter (fallback)."""

    def __init__(self, modern):
        self.modern = modern
        if modern:
            ctk.set_appearance_mode("dark")
            ctk.set_default_color_theme("blue")

    def font(self, size=12, bold=False, mono=False):
        family = MONO if mono else UI_FONT
        if self.modern:
            return ctk.CTkFont(family=family, size=size, weight="bold" if bold else "normal")
        return (family, size - 2, "bold") if bold else (family, size - 2)

    def root(self):
        if self.modern:
            r = ctk.CTk(fg_color=BG)
        else:
            r = tk.Tk()
            r.configure(bg=BG)
        return r

    def frame(self, parent, card=False, bg=None):
        color = CARD if card else (bg or "transparent")
        if self.modern:
            return ctk.CTkFrame(parent, fg_color=color, corner_radius=10 if card else 0)
        return tk.Frame(parent, bg=CARD if card else (bg if bg and bg != "transparent" else BG))

    def label(self, parent, text="", size=12, bold=False, color=FG, bg=None, mono=False, anchor="center"):
        if self.modern:
            return ctk.CTkLabel(parent, text=text, font=self.font(size, bold, mono), text_color=color,
                                fg_color=bg or "transparent", corner_radius=8 if bg else 0,
                                padx=10 if bg else 0, anchor=anchor)
        return tk.Label(parent, text=text, font=self.font(size, bold, mono), fg=color,
                        bg=bg or parent.cget("bg"), padx=8 if bg else 0, anchor=anchor)

    def set_label(self, widget, text=None, color=None, bg=None):
        if self.modern:
            kw = {}
            if text is not None:
                kw["text"] = text
            if color is not None:
                kw["text_color"] = color
            if bg is not None:
                kw["fg_color"] = bg
            widget.configure(**kw)
        else:
            kw = {}
            if text is not None:
                kw["text"] = text
            if color is not None:
                kw["fg"] = color
            if bg is not None:
                kw["bg"] = bg
            widget.configure(**kw)

    STYLES = {"primary": (GREEN, "#2bb35a", "#08210f"), "danger": (RED, "#e04848", "#2a0808"),
              "secondary": (CARD, LINE, FG)}

    def button(self, parent, text, command, kind="secondary", big=False, width=None):
        fill, hover, fg = self.STYLES[kind]
        if self.modern:
            return ctk.CTkButton(parent, text=text, command=command, fg_color=fill, hover_color=hover,
                                 text_color=fg, corner_radius=8, height=44 if big else 32,
                                 width=width or (150 if big else 110), font=self.font(14 if big else 12, big),
                                 border_width=0 if kind != "secondary" else 1, border_color=LINE)
        return tk.Button(parent, text=text, command=command, bg=fill, fg=fg, activebackground=hover,
                         activeforeground=fg, relief="flat", bd=0, padx=14 if big else 10,
                         pady=8 if big else 4, font=self.font(14 if big else 12, big), cursor="hand2")

    def set_button(self, widget, text=None, kind=None, enabled=None):
        kw = {}
        if text is not None:
            kw["text"] = text
        if kind is not None:
            fill, hover, fg = self.STYLES[kind]
            kw.update({"fg_color": fill, "hover_color": hover, "text_color": fg} if self.modern
                      else {"bg": fill, "activebackground": hover, "fg": fg})
            if self.modern:
                kw["border_width"] = 0 if kind != "secondary" else 1
        if enabled is not None:
            kw["state"] = "normal" if enabled else "disabled"
        widget.configure(**kw)

    def textbox(self, parent):
        if self.modern:
            box = ctk.CTkTextbox(parent, fg_color=PANEL, text_color=FG, corner_radius=10, border_width=1,
                                 border_color=LINE, font=self.font(12, mono=True), wrap="word")
            return box, box
        holder = tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        box = tk.Text(holder, bg=PANEL, fg=FG, insertbackground=FG, relief="flat", bd=0, padx=10, pady=8,
                      font=self.font(12, mono=True), wrap="word")
        bar = tk.Scrollbar(holder, command=box.yview)
        box.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        box.pack(side="left", fill="both", expand=True)
        return holder, box

    def tabs(self, parent, names):
        if self.modern:
            view = ctk.CTkTabview(parent, fg_color=BG, segmented_button_fg_color=PANEL,
                                  segmented_button_selected_color=CARD,
                                  segmented_button_selected_hover_color=LINE,
                                  segmented_button_unselected_color=PANEL,
                                  segmented_button_unselected_hover_color=CARD, text_color=FG,
                                  anchor="w")
            pages = {n: view.add(n) for n in names}
            for page in pages.values():
                page.configure(fg_color=BG)
            return view, pages, view.set
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=PANEL, foreground=DIM, padding=(14, 6))
        style.map("TNotebook.Tab", background=[("selected", CARD)], foreground=[("selected", FG)])
        view = ttk.Notebook(parent)
        pages = {}
        for n in names:
            page = tk.Frame(view, bg=BG)
            view.add(page, text=n)
            pages[n] = page
        return view, pages, lambda n: view.select(pages[n])

    def segmented(self, parent, values, command):
        if self.modern:
            seg = ctk.CTkSegmentedButton(parent, values=values, command=command, fg_color=PANEL,
                                         selected_color=CARD, selected_hover_color=LINE,
                                         unselected_color=PANEL, unselected_hover_color=CARD,
                                         text_color=FG, font=self.font(12))
            seg.set(values[0])
            return seg
        holder = tk.Frame(parent, bg=BG)
        var = tk.StringVar(value=values[0])
        for v in values:
            tk.Radiobutton(holder, text=v, value=v, variable=var, indicatoron=False, command=lambda v=v: command(v),
                           bg=PANEL, fg=FG, selectcolor=CARD, activebackground=LINE, relief="flat", bd=0,
                           padx=10, pady=4, font=self.font(12)).pack(side="left", padx=1)
        return holder

    def option(self, parent, values, command, width=240):
        if self.modern:
            box = ctk.CTkOptionMenu(parent, values=values, command=command, fg_color=CARD, button_color=LINE,
                                    button_hover_color=DIM, text_color=FG, width=width, font=self.font(12))
            return box, box.get, box.set, lambda vals: box.configure(values=vals)
        var = tk.StringVar(value=values[0] if values else "")
        box = ttk.Combobox(parent, textvariable=var, values=values, state="readonly", width=max(5, width // 9))
        box.bind("<<ComboboxSelected>>", lambda e: command(var.get()))
        return box, var.get, var.set, lambda vals: box.configure(values=vals)

    def slider(self, parent, low, high, steps, command):
        if self.modern:
            s = ctk.CTkSlider(parent, from_=low, to=high, number_of_steps=steps, command=command, width=200,
                              progress_color=BLUE, button_color=FG, button_hover_color=BLUE)
            return s, s.get, s.set
        var = tk.DoubleVar(value=1.0)
        s = tk.Scale(parent, from_=low, to=high, resolution=(high - low) / steps, orient="horizontal",
                     variable=var, command=lambda v: command(float(v)), bg=BG, fg=FG, troughcolor=PANEL,
                     highlightthickness=0, length=200, showvalue=False)
        return s, var.get, var.set


# ---------------------------------------------------------------------- launcher
class Launcher:
    def __init__(self):
        self.ui = UI(ctk is not None)
        ui = self.ui
        self.root = ui.root()
        self.root.title("Professor Lauda")
        self.root.geometry("940x700")
        self.root.minsize(820, 560)
        self.coach = None             # the coach process started here (Popen)
        self.coach_pid = None         # or the id of one found running when the launcher opened
        self.started = 0.0
        self.stop_asked = None
        self.ended_reported = True
        self.closing = False
        self.mover = None
        self.busy_task = None         # replay, voice test, Garage 61 import ...
        self.out_pos = 0
        self.out_rest = ""
        self.events_path = None
        self.events_pos = 0
        self.muted = False
        self.saw_error = False
        self.update_note = ""
        self.filter = "All"
        self.reset_cards()

        # header
        head = ui.frame(self.root)
        head.pack(fill="x", padx=18, pady=(14, 6))
        ui.label(head, "Professor Lauda", size=20, bold=True).pack(side="left")
        self.version = ui.label(head, "", size=12, color=DIM)
        self.version.pack(side="left", padx=(12, 0), pady=(6, 0))
        self.badge = ui.label(head, "Stopped", size=12, bold=True, color=DIM, bg=PANEL)
        self.badge.pack(side="right")

        # cards
        cards = ui.frame(self.root)
        cards.pack(fill="x", padx=18, pady=6)
        self.card_values = {}
        for k, title in enumerate(("Car · track", "Session · lap", "Last · best", "Incidents")):
            card = ui.frame(cards, card=True)
            card.grid(row=0, column=k, sticky="nsew", padx=(0 if k == 0 else 10, 0))
            cards.grid_columnconfigure(k, weight=(4, 3, 3, 2)[k], uniform="cards")
            ui.label(card, title, size=11, color=DIM, anchor="w").pack(fill="x", padx=14, pady=(10, 0))
            value = ui.label(card, "-", size=15 if k in (0, 2) else 18, bold=True, anchor="w")
            value.pack(fill="x", padx=14, pady=(0, 10))
            self.card_values[title] = value

        # controls
        bar = ui.frame(self.root)
        bar.pack(fill="x", padx=18, pady=(10, 4))
        self.start_btn = ui.button(bar, "Start coach", self.start_or_stop, kind="primary", big=True)
        self.start_btn.pack(side="left")
        self.mute_btn = ui.button(bar, "Mute", self.mute)
        self.mute_btn.pack(side="left", padx=(10, 0))
        self.replay_btn = ui.button(bar, "Replay session", self.replay, width=130)
        self.replay_btn.pack(side="left", padx=(10, 0))
        self.move_btn = ui.button(bar, "Move overlay", self.move, width=120)
        self.move_btn.pack(side="left", padx=(10, 0))
        self.filters = ui.segmented(bar, list(FILTERS), self.set_filter)
        self.filters.pack(side="right")

        # tabs
        self.tabview, pages, self.show_tab = ui.tabs(self.root, ["Live", "Summary", "Settings"])
        self.tabview.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        holder, self.log_box = ui.textbox(pages["Live"])
        holder.pack(fill="both", expand=True, padx=4, pady=4)
        for kind, color in KINDS.items():
            self.log_box.tag_config(kind, foreground=color)
        self.log_box.tag_config("time", foreground="#59626b")
        self.log_box.configure(state="disabled")

        top = ui.frame(pages["Summary"])
        top.pack(fill="x", padx=4, pady=(4, 6))
        self.summary_title = ui.label(top, "No summary yet", size=12, color=DIM)
        self.summary_title.pack(side="left")
        ui.button(top, "Open in Notepad", self.open_summary, width=140).pack(side="right")
        holder, self.summary_box = ui.textbox(pages["Summary"])
        holder.pack(fill="both", expand=True, padx=4, pady=4)
        self.summary_path = None

        self.build_settings(pages["Settings"])
        self.load_voices()
        self.root.protocol("WM_DELETE_WINDOW", self.quit)

        self.log(f"Folder: {HERE}", "info")
        if not self.ui.modern:
            self.log("Tip: Settings > Install the new look (CustomTkinter) for the modern window", "info")
        self.reattach()
        self.refresh()
        self.root.after(200, self.pump)

    # ------------------------------------------------------------------ settings tab
    def build_settings(self, page):
        ui = self.ui
        voice = ui.frame(page, card=True)
        voice.pack(fill="x", padx=4, pady=(6, 8))
        ui.label(voice, "Voice", size=13, bold=True).pack(anchor="w", padx=14, pady=(10, 4))
        row = ui.frame(voice, bg=CARD)
        row.pack(fill="x", padx=14, pady=(0, 12))
        self.voice_box, self.voice_get, self.voice_set, self.voice_values = ui.option(
            row, ["Windows voice"], lambda v: self.save_voice())
        self.voice_box.pack(side="left")
        ui.label(row, "Speed", size=11, color=DIM, bg=None).pack(side="left", padx=(16, 6))
        self.speed_box, self.speed_get, self.speed_set = ui.slider(row, 0.8, 1.4, 12, self.speed_moved)
        self.speed_box.pack(side="left")
        self.speed_label = ui.label(row, "1.00", size=11, color=DIM)
        self.speed_label.pack(side="left", padx=(8, 0))
        ui.button(row, "Test", self.test_voice, width=80).pack(side="left", padx=(16, 0))
        ui.button(row, "Setup voice", self.setup_voice, width=110).pack(side="left", padx=(8, 0))

        race = ui.frame(page, card=True)
        race.pack(fill="x", padx=4, pady=8)
        ui.label(race, "Race and overlay", size=13, bold=True).pack(anchor="w", padx=14, pady=(10, 4))
        row = ui.frame(race, bg=CARD)
        row.pack(fill="x", padx=14, pady=(0, 12))
        settings = load_settings()
        ui.label(row, "Fuel margin, laps", size=11, color=DIM, bg=None).pack(side="left", padx=(0, 6))
        margins = ["0.0", "0.1", "0.2", "0.3", "0.5", "1.0"]
        box, _, put, _ = ui.option(row, margins, lambda v: self.save_race("fuel_margin_laps", float(v)), width=80)
        box.pack(side="left")
        margin = float(settings.get("fuel_margin_laps", 0.2))
        if margin == 1.0 and not settings.get("margin_rev6"):
            margin = 0.2                                  # the coach moves the old default at the next Start
        put(f"{margin:.1f}")
        shown = {"On": True, "Off": False}
        for label, key in (("Race panel", "race_panel"), ("Lap card", "lap_card")):
            ui.label(row, label, size=11, color=DIM, bg=None).pack(side="left", padx=(18, 6))
            box, _, put, _ = ui.option(row, ["On", "Off"], lambda v, k=key: self.save_race(k, shown[v]), width=80)
            box.pack(side="left")
            put("On" if settings.get(key, True) else "Off")

        tools = ui.frame(page, card=True)
        tools.pack(fill="x", padx=4, pady=8)
        ui.label(tools, "Tools", size=13, bold=True).pack(anchor="w", padx=14, pady=(10, 4))
        row = ui.frame(tools, bg=CARD)
        row.pack(fill="x", padx=14, pady=(0, 12))
        ui.button(row, "Import Garage 61 laps", self.g61, width=170).pack(side="left")
        ui.button(row, "Open folder", self.open_folder, width=110).pack(side="left", padx=(8, 0))
        ui.button(row, "Version history", self.history, width=130).pack(side="left", padx=(8, 0))
        ui.button(row, "Check for updates", lambda: self.update_code(log_none=True), width=140).pack(
            side="left", padx=(8, 0))

        look = ui.frame(page, card=True)
        look.pack(fill="x", padx=4, pady=8)
        ui.label(look, "Look", size=13, bold=True).pack(anchor="w", padx=14, pady=(10, 4))
        row = ui.frame(look, bg=CARD)
        row.pack(fill="x", padx=14, pady=(0, 12))
        if self.ui.modern:
            ui.label(row, f"CustomTkinter {getattr(ctk, '__version__', '')} is installed.", size=11,
                     color=DIM).pack(side="left")
        else:
            ui.label(row, "The modern look needs CustomTkinter.", size=11, color=DIM).pack(side="left")
            ui.button(row, "Install the new look", self.install_look, kind="primary", width=170).pack(
                side="left", padx=(12, 0))

    # ------------------------------------------------------------------ log
    def log(self, text, kind=None):
        """One line in the live log, with the time and its colour."""
        kind = kind or kind_of(text)
        box = self.log_box
        at_end = box.yview()[1] >= 0.995
        box.configure(state="normal")
        box.insert("end", datetime.now().strftime("%H:%M:%S  "), ("time", kind))
        box.insert("end", text.rstrip() + "\n", (kind,))
        lines = int(box.index("end-1c").split(".")[0])
        if lines > MAX_LOG_LINES:
            box.delete("1.0", f"{lines - MAX_LOG_LINES}.0")
        box.configure(state="disabled")
        if at_end:
            box.see("end")
        if kind == "error" and "Traceback" in text:
            self.saw_error = True

    def log_later(self, text, kind=None):
        self.root.after(0, self.log, text, kind)

    def set_filter(self, name):
        self.filter = name
        shown = FILTERS[name]
        for kind in KINDS:
            self.log_box.tag_config(kind, elide=kind not in shown)
        self.log_box.see("end")

    # ------------------------------------------------------------------ cards and status
    def reset_cards(self):
        self.info = {"car": "-", "track": "", "session": "", "laps": 0, "last": None, "best": None,
                     "incidents": 0, "inc_sum": 0}

    def show_cards(self):
        i = self.info
        car = short_car(i["car"]) or "-"
        track = i["track"]
        self.ui.set_label(self.card_values["Car · track"], text=f"{car} · {track}" if track else car)
        session = i["session"] or "-"
        lap = f" · lap {i['laps'] + 1}" if i["session"] else ""
        self.ui.set_label(self.card_values["Session · lap"], text=f"{session}{lap}")
        self.ui.set_label(self.card_values["Last · best"], text=f"{lap_text(i['last'])} · {lap_text(i['best'])}")
        count = max(i["incidents"], i["inc_sum"])
        self.ui.set_label(self.card_values["Incidents"], text=f"{count}x",
                          color=FG if count == 0 else (AMBER if count < 8 else RED))

    def on_event(self, ev):
        kind = ev.get("kind")
        i = self.info
        if kind == "car_track":
            i["car"], i["track"] = ev.get("car") or "-", ev.get("track") or ""
        elif kind == "session":
            i.update(session=ev.get("session") or "", laps=0, last=None, best=None, incidents=0, inc_sum=0)
        elif kind == "lap":
            i["laps"] = max(i["laps"], int(ev.get("lap") or 0))
            t = ev.get("time")
            if t and t > 0:
                i["last"] = t
                if ev.get("clean", True):              # rev 5.3: laps with wheels off don't count as best
                    i["best"] = t if not i["best"] else min(i["best"], t)
            if isinstance(ev.get("incidents"), (int, float)):
                i["incidents"] = int(ev["incidents"])
        elif kind == "incident":
            i["inc_sum"] += int(ev.get("points") or 0)
        else:
            return
        self.show_cards()

    def set_badge(self, text, color, bg):
        self.ui.set_label(self.badge, text=text, color=color, bg=bg)

    def coach_running(self):
        if self.coach is not None:
            return self.coach.poll() is None
        return pid_alive(self.coach_pid)

    def refresh(self):
        """Every half second: buttons, badge, version and the end of a run."""
        running = self.coach_running()
        rev = revision() or (newest_coach().name if newest_coach() else "no coach here")
        self.ui.set_label(self.version, text=rev + (f" · {self.update_note}" if self.update_note else ""))
        if running:
            late = self.stop_asked is not None and time.time() - self.stop_asked > 25
            self.ui.set_button(self.start_btn, text="Force stop" if late else "Stop coach", kind="danger")
            self.ui.set_button(self.mute_btn, text="Unmute" if self.muted else "Mute", enabled=True)
            if self.stop_asked is not None:
                self.set_badge("Stopping", AMBER, AMBER_D)
        else:
            self.ui.set_button(self.start_btn, text="Start coach", kind="primary")
            self.ui.set_button(self.mute_btn, text="Mute", enabled=False)
            if not self.ended_reported:
                self.coach_ended()
            elif self.busy_task:
                self.set_badge(self.busy_task, BLUE, BLUE_D)
            elif self.running_mover():
                self.set_badge("Moving overlay", AMBER, AMBER_D)
            elif not self.saw_error:
                self.set_badge("Stopped", DIM, PANEL)
        if not self.running_mover():
            self.ui.set_button(self.move_btn, text="Move overlay")
        if self.closing and not running:
            self.root.destroy()
            return
        self.root.after(500, self.refresh)

    def running_mover(self):
        return self.mover is not None and self.mover.poll() is None

    # ------------------------------------------------------------------ reading the coach
    def pump(self):
        """Every 0.2 s: new output lines and new events from the running coach."""
        try:
            self.read_output()
            self.read_events()
        except Exception as exc:                       # never let the window stop updating
            self.log(f"Launcher: could not read the coach output ({exc})", "error")
        self.root.after(200, self.pump)

    def read_output(self):
        if self.ended_reported and not self.coach_running():
            return
        try:
            with open(OUTPUT, "rb") as fh:
                fh.seek(self.out_pos)
                data = fh.read()
                self.out_pos = fh.tell()
        except OSError:
            return
        if not data:
            return
        text = self.out_rest + data.decode("utf-8", errors="replace").replace("\r\n", "\n")
        lines = text.split("\n")
        self.out_rest = lines.pop()
        for line in lines:
            if not line.strip():
                continue
            self.watch_line(line)
            self.log(line)

    def watch_line(self, line):
        text = line.strip()
        if text in ("[voice] Muted", "[muted] Muted"):
            self.muted = True
        elif text == "[voice] Agent on":
            self.muted = False
        if self.stop_asked is None and self.coach_running():
            if text.startswith("Waiting for iRacing") or text.startswith("iRacing disconnected"):
                self.set_badge("Waiting for iRacing", AMBER, AMBER_D)
            elif text.startswith("Connected."):
                self.set_badge("Coaching", GREEN, GREEN_D)
            elif text.startswith("Another coach is already running"):
                self.set_badge("Already running", AMBER, AMBER_D)

    def read_events(self):
        if self.ended_reported and not self.coach_running():
            return
        if self.events_path is None:
            found = [p for p in (HERE / "logs").glob("coach_*_events.jsonl")
                     if p.stat().st_mtime >= self.started - 5]
            if not found:
                return
            self.events_path = max(found, key=lambda p: p.stat().st_mtime)
            self.events_pos = 0
        try:
            with open(self.events_path, "rb") as fh:
                fh.seek(self.events_pos)
                data = fh.read()
        except OSError:
            return
        end = data.rfind(b"\n")
        if end < 0:
            return
        self.events_pos += end + 1
        for raw in data[:end].split(b"\n"):
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            self.on_event(ev)
        # a new run file appears when the car or track changes
        newer = [p for p in (HERE / "logs").glob("coach_*_events.jsonl")
                 if p.stat().st_mtime > self.events_path.stat().st_mtime + 1 and p != self.events_path]
        if newer:
            self.events_path, self.events_pos = max(newer, key=lambda p: p.stat().st_mtime), 0

    # ------------------------------------------------------------------ start, stop, mute
    def start_or_stop(self):
        if self.coach_running():
            self.stop()
        else:
            self.start()

    def start(self):
        if self.busy_task:
            self.log(f"Wait for {self.busy_task.lower()} to finish", "warn")
            return
        if self.running_mover():
            self.log("Press Done on Move overlay first", "warn")
            return
        self.set_badge("Updating", BLUE, BLUE_D)
        self.ui.set_button(self.start_btn, enabled=False)

        def work():
            self.update_code(quiet=True)
            self.root.after(0, self.launch)
        threading.Thread(target=work, daemon=True).start()

    def launch(self):
        self.ui.set_button(self.start_btn, enabled=True)
        coach = newest_coach()
        if coach is None:
            self.log("No coach found in this folder (run_coach.py)", "error")
            return
        (HERE / "logs").mkdir(exist_ok=True)
        for flag in ("stop.flag", "command.flag"):
            try:
                (HERE / flag).unlink()
            except OSError:
                pass
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        out = open(OUTPUT, "wb")
        try:
            self.coach = subprocess.Popen([python_exe(), "-u", str(coach)], cwd=HERE, stdout=out,
                                          stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env,
                                          creationflags=NO_WINDOW if os.name == "nt" else 0)
        except Exception as exc:
            self.log(f"Could not start the coach: {exc}", "error")
            return
        finally:
            out.close()
        self.coach_pid = self.coach.pid
        self.begin_run()
        self.log(f"Starting {coach.name} ({revision() or 'old single-file coach'})", "info")
        self.set_badge("Starting", AMBER, AMBER_D)

    def begin_run(self):
        self.started = time.time()
        self.stop_asked = None
        self.ended_reported = False
        self.saw_error = False
        self.out_pos, self.out_rest = 0, ""
        self.events_path, self.events_pos = None, 0
        self.muted = False
        self.reset_cards()
        self.show_cards()
        self.show_tab("Live")

    def reattach(self):
        """A coach started earlier and still running: show it again (rev 5.1+ writes coach.pid)."""
        try:
            pid = int((HERE / "coach.pid").read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return
        if not pid_alive(pid):
            return
        self.coach, self.coach_pid = None, pid
        self.begin_run()
        try:
            self.started = (HERE / "coach.pid").stat().st_mtime
        except OSError:
            pass
        self.log("The coach was already running: showing it again", "info")
        self.set_badge("Coaching", GREEN, GREEN_D)

    def stop(self):
        if not self.coach_running():
            return
        if self.stop_asked is not None and time.time() - self.stop_asked > 25:
            try:
                if self.coach is not None:
                    self.coach.kill()
                else:
                    os.kill(self.coach_pid, signal.SIGTERM)
            except Exception as exc:
                self.log(f"Could not force-stop the coach: {exc}", "error")
            self.log("Coach force-stopped (no summary for this run). logs\\console_*.txt shows where it hung",
                     "warn")
            return
        self.stop_asked = time.time()
        (HERE / "stop.flag").write_text("stop", encoding="utf-8")
        self.set_badge("Stopping", AMBER, AMBER_D)
        self.log("Stopping: the coach saves its summary and closes (the tyre model refit can take a minute)",
                 "info")

    def mute(self):
        if not self.coach_running():
            return
        path = HERE / "command.flag"
        try:
            old = path.read_text(encoding="utf-8") if path.exists() else ""
            path.write_text(old + " mute", encoding="utf-8")
        except OSError as exc:
            self.log(f"Could not reach the coach: {exc}", "error")

    def coach_ended(self):
        self.ended_reported = True
        self.read_output()
        if self.out_rest.strip():
            self.log(self.out_rest)
            self.out_rest = ""
        code = self.coach.returncode if self.coach is not None else 0
        self.stop_asked = None
        if code not in (0, None) or self.saw_error:
            self.saw_error = True                      # the badge stays on Error until the next Start
            self.set_badge("Error", RED, RED_D)
            self.log(f"The coach stopped with an error (code {code}). The lines above show why; "
                     "logs\\console_*.txt has the full log for Claude.", "error")
        else:
            self.set_badge("Stopped", DIM, PANEL)
            self.log("Coach closed", "info")
        found = [p for p in (HERE / "logs").glob("coach_*_summary.txt") if p.stat().st_mtime >= self.started - 5]
        if found:
            self.load_summary(max(found, key=lambda p: p.stat().st_mtime))
            self.show_tab("Summary")
        self.coach, self.coach_pid = None, None

    # ------------------------------------------------------------------ summary
    def load_summary(self, path):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            self.log(f"Could not read {path.name}: {exc}", "error")
            return
        self.summary_path = path
        self.ui.set_label(self.summary_title, text=f"{path.name}  ·  "
                          f"{datetime.fromtimestamp(path.stat().st_mtime):%d %b %H:%M}", color=FG)
        box = self.summary_box
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("end", text)
        box.configure(state="disabled")
        box.see("1.0")

    def save_race(self, key, value):
        """Race settings: kept in settings.json, used from the next Start."""
        save_settings({key: value, "margin_rev6": True})
        self.log(f"Setting saved: {key.replace('_', ' ')} = {value}. Used from the next Start", "info")

    def open_summary(self):
        path = self.summary_path
        if path is None:
            found = sorted((HERE / "logs").glob("coach_*_summary.txt"), key=lambda p: p.stat().st_mtime)
            path = found[-1] if found else None
            if path is not None:
                self.load_summary(path)
        if path is not None and os.name == "nt":
            os.startfile(path)
        elif path is None:
            self.log("No summary yet", "info")

    # ------------------------------------------------------------------ background tasks
    def run_task(self, name, args, done=None):
        """Run a command in the background and copy its output into the live log."""
        if self.busy_task:
            self.log(f"Wait for {self.busy_task.lower()} to finish", "warn")
            return
        self.busy_task = name

        def work():
            code = None
            try:
                proc = subprocess.Popen(args, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        stdin=subprocess.DEVNULL, text=True, errors="replace",
                                        env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1"),
                                        creationflags=NO_WINDOW if os.name == "nt" else 0)
                for line in proc.stdout:
                    if line.strip():
                        self.log_later(line)
                code = proc.wait()
                self.log_later(f"{name} finished" + ("" if code == 0 else f" (code {code})"),
                               "info" if code == 0 else "error")
            except Exception as exc:
                self.log_later(f"Could not run {name.lower()}: {exc}", "error")

            def finish():
                self.busy_task = None
                if done:
                    done(code)
            self.root.after(0, finish)
        threading.Thread(target=work, daemon=True).start()

    def replay(self):
        coach = newest_coach()
        if coach is None or self.coach_running():
            self.log("Stop the coach first, then replay", "warn")
            return
        start = Path.home() / "Documents" / "iRacing" / "telemetry"
        files = filedialog.askopenfilenames(title="Telemetry to replay", initialdir=start if start.exists() else HERE,
                                            filetypes=[("iRacing telemetry", "*.ibt")])
        if not files:
            return
        self.show_tab("Live")
        self.log(f"Replaying {len(files)} file(s) with {coach.name}...", "info")
        began = time.time()

        def show(code):
            found = [p for p in (HERE / "replays").glob("*/logs/coach_*_summary.txt")
                     if p.stat().st_mtime >= began - 5]
            if found:
                self.load_summary(max(found, key=lambda p: p.stat().st_mtime))
                self.show_tab("Summary")
        self.run_task("Replaying", [python_exe(), "-u", str(coach), "--replay", *files], done=show)

    def move(self):
        if self.running_mover():
            (HERE / "stop.flag").write_text("stop", encoding="utf-8")
            self.log("Overlay position saved", "info")
            return
        coach = newest_coach()
        if coach is None or self.coach_running():
            self.log("Stop the coach first, then move the overlay", "warn")
            return
        self.mover = subprocess.Popen([python_exe(), str(coach), "--move-overlay"], cwd=HERE,
                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL, creationflags=NO_WINDOW if os.name == "nt" else 0)
        self.ui.set_button(self.move_btn, text="Done")
        self.log("Drag the panel into place, then press Done", "info")

    def g61(self):
        self.show_tab("Live")
        self.log("Importing Garage 61 laps...", "info")
        self.run_task("Importing", [python_exe(), "-u", str(HERE / "build_reference.py"), "--g61"])

    def open_folder(self):
        if os.name == "nt":
            os.startfile(HERE)

    def install_look(self):
        self.show_tab("Live")
        self.log("Installing CustomTkinter (needs internet)...", "info")

        def done(code):
            if code == 0:
                self.log("Installed. Close and reopen the launcher for the new look.", "info")
        self.run_task("Installing", [python_exe(), "-m", "pip", "install", "--upgrade", "customtkinter"], done=done)

    # ------------------------------------------------------------------ git
    def git(self, *args):
        """Run git in the folder; None when git or the repository is not there."""
        exe = shutil.which("git")
        if exe is None or not (HERE / ".git").exists():
            return None
        try:
            return subprocess.run([exe, *args], cwd=HERE, capture_output=True, text=True, errors="replace",
                                  timeout=30, stdin=subprocess.DEVNULL,
                                  creationflags=NO_WINDOW if os.name == "nt" else 0)
        except Exception as exc:
            self.log_later(f"git: {exc}", "error")
            return None

    def update_code(self, quiet=False, log_none=False):
        """Download the newest coach from GitHub (fast-forward only: local edits stop it)."""
        before = self.git("rev-parse", "--short", "HEAD")
        if before is None:
            self.update_note = "not linked to GitHub"
            if log_none:
                self.log_later("Updates need git and this folder set up as a clone of Professor_Lauda "
                               "(see README.md)", "warn")
            return
        out = self.git("pull", "--ff-only", "-q")
        if out is None or out.returncode != 0:
            reason = ((out.stderr or out.stdout).strip().splitlines() or ["no connection"])[-1] if out else "git failed"
            self.update_note = "update skipped"
            self.log_later(f"Update skipped: {reason}", "warn")
            return
        after = self.git("rev-parse", "--short", "HEAD")
        if after is not None and after.stdout.strip() != before.stdout.strip():
            self.update_note = "just updated"
            self.log_later(f"Updated to {revision() or after.stdout.strip()}", "info")
        else:
            self.update_note = "up to date"
            if not quiet:
                self.log_later("Already the newest version", "info")

    def history(self):
        out = self.git("log", "--date=format:%d %b %H:%M", "--pretty=%h  %ad  %s", "-15")
        self.show_tab("Live")
        if out is None:
            self.log("Version history needs git and this folder set up as a clone of Professor_Lauda "
                     "(see README.md)", "warn")
            return
        self.log("Versions (newest first):", "info")
        for line in out.stdout.splitlines():
            self.log("   " + line, "info")

    # ------------------------------------------------------------------ voice
    def load_voices(self):
        names = ["Windows voice"] + sorted(p.stem for p in (HERE / "voices").glob("*.onnx"))
        self.voice_values(names)
        choice = load_settings().get("voice") or {}
        if choice.get("engine") == "sapi":
            self.voice_set("Windows voice")
        else:
            model = choice.get("model")
            self.voice_set(model if model in names else (names[1] if len(names) > 1 else names[0]))
        speed = float(choice.get("speed", 1.0))
        self.speed_set(speed)
        self.ui.set_label(self.speed_label, text=f"{speed:.2f}")

    def speed_moved(self, value):
        self.ui.set_label(self.speed_label, text=f"{float(value):.2f}")
        self.save_voice()

    def save_voice(self):
        name = self.voice_get()
        if name == "Windows voice":
            save_settings({"voice": {"engine": "sapi"}})
        else:
            save_settings({"voice": {"engine": "piper", "model": name, "speed": round(float(self.speed_get()), 2)}})

    def test_voice(self):
        coach = newest_coach()
        if coach is None:
            return
        self.save_voice()
        self.show_tab("Live")
        self.log(f"Testing {self.voice_get()}...", "info")
        self.run_task("Testing voice", [python_exe(), "-u", str(coach), "--say", SAMPLE])

    def setup_voice(self):
        self.show_tab("Live")
        self.log("Setting up the Piper voice (needs internet, a few minutes)...", "info")
        py = python_exe()
        folder = HERE / "voices"
        folder.mkdir(exist_ok=True)
        script = (
            "import subprocess, sys\n"
            "py = sys.executable\n"
            "subprocess.run([py, '-m', 'pip', 'install', '--upgrade', 'piper-tts', 'onnxruntime', 'numpy'], check=False)\n"
            f"for v in {VOICES!r}:\n"
            "    for mod in ('piper_tts.download_voices', 'piper.download_voices'):\n"
            f"        r = subprocess.run([py, '-m', mod, v, '--download-dir', r'{folder}'])\n"
            "        if r.returncode == 0:\n"
            "            print('voice ready:', v); break\n"
            "    else:\n"
            "        print('could not download', v)\n"
        )
        self.run_task("Setting up voice", [py, "-u", "-c", script], done=lambda code: self.load_voices())

    # ------------------------------------------------------------------ closing
    def quit(self):
        if self.running_mover():
            (HERE / "stop.flag").write_text("stop", encoding="utf-8")
        if not self.coach_running():
            self.root.destroy()
            return
        answer = messagebox.askyesnocancel(
            "The coach is running",
            "Stop the coach before closing?\n\n"
            "Yes: stop it (the summary is saved), then close.\n"
            "No: close this window and leave the coach running. Open the launcher again to see it.")
        if answer is None:
            return
        if answer:
            self.stop()
            self.closing = True                        # refresh() closes the window when the coach has ended
        else:
            self.root.destroy()


if __name__ == "__main__":
    Launcher().root.mainloop()
