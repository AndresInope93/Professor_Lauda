"""
iRacing Coach launcher
======================

One window instead of commands. It runs run_coach.py if the folder has one, else the
newest coach_rev*.py, so after an update there is nothing to change: press Start.

  Start coach        the coach, in its own console window (you can read it live)
  Stop coach         asks the coach to stop and save its summary
  Move overlay       drag the panel, then press Done
  Garage 61 laps     imports the CSVs in "Garage61 Files" (build_reference.py --g61)
  Last summary       opens the newest session summary
  Replay session     pick .ibt files; the coach replays them in seconds (rev 5.0+) and
                     opens the summary. Nothing in the folder changes: it works on a copy
                     in replays\\.
  Updates            when the folder is a git clone of github.com/AndresInope93/Professor_Lauda,
                     every Start first downloads the newest version (git pull), so a new
                     revision arrives even when Claude could not reach this PC.
  History            the versions so far (git log). Your references, car files, settings
                     and logs are not in git: they stay on this PC and are never changed
                     by an update.
  Voice              pick the voice and speed, Test, Setup voice (downloads Piper)

Open it by double-clicking this file or a desktop shortcut to it (Windows Smart App
Control blocks a self-built .exe; Python itself is signed).

If the coach stops with an error or freezes, its window and logs/console_*.txt show
what happened; Stop turns into Force stop if the coach does not close within 25 s.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

HERE = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
VOICES = ["en_GB-alan-medium", "en_US-ryan-high", "en_US-lessac-medium"]   # downloaded by Setup voice
SAMPLE = "Lesmo 2 exit. Wait for the wheel. Focus Rettifilo, braked 12 metres early, plus 0.3"
NEW_CONSOLE = 0x00000010
NO_WINDOW = 0x08000000

BG, PANEL, FG, DIM = "#101418", "#1b2128", "#e8e8e8", "#7a828a"
GREEN, RED, AMBER = "#35d06a", "#ff4d4d", "#ffb020"


def python_exe(console=True):
    """The Python that runs the coach (the launcher itself may be a frozen .exe)."""
    if not getattr(sys, "frozen", False):
        exe = Path(sys.executable)
        if exe.name.lower() == "pythonw.exe" and console:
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


class Launcher:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("iRacing Coach")
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        self.coach = None             # the running coach process
        self.stop_asked = None        # when Stop was pressed
        self.coach_reported = True    # the end of the last coach run has been reported
        self.mover = None             # the overlay-move process
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TButton", padding=(10, 6), font=("Segoe UI", 10))
        style.configure("Big.TButton", padding=(14, 10), font=("Segoe UI", 12, "bold"))
        style.configure("TCombobox", padding=4)

        top = tk.Frame(self.root, bg=BG)
        top.pack(fill="x", padx=14, pady=(12, 4))
        tk.Label(top, text="iRACING COACH", bg=BG, fg=FG, font=("Segoe UI", 16, "bold")).pack(side="left")
        self.version = tk.Label(top, text="", bg=BG, fg=DIM, font=("Segoe UI", 10))
        self.version.pack(side="left", padx=10)
        self.state = tk.Label(top, text="", bg=BG, fg=DIM, font=("Segoe UI", 11, "bold"))
        self.state.pack(side="right")

        run = tk.Frame(self.root, bg=BG)
        run.pack(fill="x", padx=14, pady=6)
        self.start_btn = ttk.Button(run, text="Start coach", style="Big.TButton", command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(run, text="Stop coach", style="Big.TButton", command=self.stop)
        self.stop_btn.pack(side="left", padx=8)
        self.move_btn = ttk.Button(run, text="Move overlay", command=self.move)
        self.move_btn.pack(side="left", padx=(16, 0))

        tools = tk.Frame(self.root, bg=BG)
        tools.pack(fill="x", padx=14, pady=4)
        ttk.Button(tools, text="Import Garage 61 laps", command=self.g61).pack(side="left")
        ttk.Button(tools, text="Last summary", command=self.summary).pack(side="left", padx=8)
        ttk.Button(tools, text="Replay session", command=self.replay).pack(side="left", padx=(0, 8))
        ttk.Button(tools, text="History", command=self.history).pack(side="left", padx=(0, 8))
        ttk.Button(tools, text="Open folder", command=lambda: os.startfile(HERE)).pack(side="left")

        vbox = tk.LabelFrame(self.root, text=" Voice ", bg=BG, fg=DIM, font=("Segoe UI", 9, "bold"),
                             bd=1, relief="solid", labelanchor="nw")
        vbox.pack(fill="x", padx=14, pady=(10, 4))
        row = tk.Frame(vbox, bg=BG)
        row.pack(fill="x", padx=8, pady=8)
        self.voice = tk.StringVar()
        self.voice_box = ttk.Combobox(row, textvariable=self.voice, state="readonly", width=26)
        self.voice_box.pack(side="left")
        self.voice_box.bind("<<ComboboxSelected>>", lambda e: self.save_voice())
        tk.Label(row, text="speed", bg=BG, fg=DIM, font=("Segoe UI", 9)).pack(side="left", padx=(12, 2))
        self.speed = tk.DoubleVar(value=1.0)
        tk.Scale(row, from_=0.8, to=1.4, resolution=0.05, orient="horizontal", variable=self.speed,
                 length=120, bg=BG, fg=FG, troughcolor=PANEL, highlightthickness=0,
                 command=lambda v: self.save_voice()).pack(side="left")
        ttk.Button(row, text="Test", command=self.test_voice).pack(side="left", padx=8)
        ttk.Button(row, text="Setup voice", command=self.setup_voice).pack(side="left")

        self.out = tk.Text(self.root, height=12, width=86, bg=PANEL, fg=FG, insertbackground=FG,
                           font=("Consolas", 9), bd=0, wrap="word")
        self.out.pack(padx=14, pady=(6, 14))
        self.load_voices()
        self.log(f"Folder: {HERE}")
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.refresh()

    # ------------------------------------------------------------------ helpers
    def log(self, text):
        self.out.insert("end", text.rstrip() + "\n")
        self.out.see("end")

    def log_later(self, text):
        self.root.after(0, self.log, text)

    def run_logged(self, args, done=None):
        """Run a command in the background and copy its output into the window."""
        def work():
            try:
                proc = subprocess.Popen(args, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        text=True, errors="replace", creationflags=NO_WINDOW)
                for line in proc.stdout:
                    self.log_later(line)
                proc.wait()
                self.log_later(f"-- finished ({proc.returncode})")
            except Exception as exc:
                self.log_later(f"-- could not run: {exc}")
            if done:
                self.root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def running(self, proc):
        return proc is not None and proc.poll() is None

    def report_end(self):
        """When the coach has closed: say how, and show the end of its console log after an error."""
        if self.coach_reported or self.coach is None or self.coach.poll() is None:
            return
        self.coach_reported = True
        self.stop_asked = None
        code = self.coach.returncode
        if code == 0:
            self.log("Coach closed")
            return
        self.log(f"Coach closed with an error (code {code}). The end of its console log:")
        logs = sorted((HERE / "logs").glob("console_*.txt"), key=lambda p: p.stat().st_mtime)
        if logs:
            try:
                lines = logs[-1].read_text(encoding="utf-8", errors="replace").splitlines()[-15:]
                for line in lines:
                    self.log("   " + line)
                self.log(f"Full log: {logs[-1]}")
            except Exception as exc:
                self.log(f"Could not read {logs[-1].name}: {exc}")

    def refresh(self):
        self.report_end()
        coach = newest_coach()
        label = coach.name if coach else "no coach here"
        if coach is not None and coach.name == "run_coach.py":
            label = f"run_coach.py ({revision() or 'rev ?'})"
        self.version.config(text=label)
        if self.running(self.coach):
            self.state.config(text="RUNNING", fg=GREEN)
        elif self.running(self.mover):
            self.state.config(text="MOVING OVERLAY", fg=AMBER)
        else:
            self.state.config(text="STOPPED", fg=DIM)
            self.move_btn.config(text="Move overlay")
        busy = self.running(self.coach) or self.running(self.mover)
        self.start_btn.state(["disabled"] if busy or coach is None else ["!disabled"])
        self.stop_btn.state(["!disabled"] if self.running(self.coach) else ["disabled"])
        late = self.stop_asked is not None and time.time() - self.stop_asked > 25
        self.stop_btn.config(text="Force stop" if (late and self.running(self.coach)) else "Stop coach")
        self.root.after(500, self.refresh)

    # ------------------------------------------------------------------ actions
    def start(self):
        coach = newest_coach()
        if coach is None or self.running(self.coach):
            return
        self.update_code()
        coach = newest_coach()
        self.log(f"Starting {coach.name}")
        self.coach = subprocess.Popen([python_exe(), str(coach)], cwd=HERE, creationflags=NEW_CONSOLE)
        self.coach_reported, self.stop_asked = False, None

    def stop(self):
        if not self.running(self.coach):
            return
        if self.stop_asked is not None and time.time() - self.stop_asked > 25:
            self.coach.kill()                     # it did not answer the stop request
            self.log("Coach force-stopped (no summary for this run). Check logs/console_*.txt for why it hung")
            return
        self.stop_asked = time.time()
        (HERE / "stop.flag").write_text("stop", encoding="utf-8")
        self.state.config(text="STOPPING", fg=AMBER)
        self.log("Stopping: the coach saves its summary and closes (the tyre model refit can take a minute)")

    def move(self):
        if self.running(self.mover):
            (HERE / "stop.flag").write_text("stop", encoding="utf-8")
            self.log("Overlay position saved")
            return
        coach = newest_coach()
        if coach is None or self.running(self.coach):
            self.log("Stop the coach first, then move the overlay")
            return
        self.mover = subprocess.Popen([python_exe(), str(coach), "--move-overlay"], cwd=HERE,
                                      creationflags=NO_WINDOW)
        self.move_btn.config(text="Done")
        self.log("Drag the panel into place, then press Done")

    def g61(self):
        self.log("Importing Garage 61 laps...")
        self.run_logged([python_exe(), str(HERE / "build_reference.py"), "--g61"])

    def git(self, *args):
        """Run git in the folder; None when git or the repository is not there."""
        exe = shutil.which("git")
        if exe is None or not (HERE / ".git").exists():
            return None
        try:
            out = subprocess.run([exe, *args], cwd=HERE, capture_output=True, text=True,
                                 errors="replace", timeout=30, creationflags=NO_WINDOW)
            return out
        except Exception as exc:
            self.log(f"git: {exc}")
            return None

    def update_code(self):
        """Download the newest coach from GitHub before a run (fast-forward only: local edits stop it)."""
        before = self.git("rev-parse", "--short", "HEAD")
        if before is None:
            return
        out = self.git("pull", "--ff-only", "-q")
        if out is None:
            return
        if out.returncode != 0:
            self.log("Update skipped: " + (out.stderr or out.stdout).strip().splitlines()[-1:][0]
                     if (out.stderr or out.stdout).strip() else "Update skipped")
            return
        after = self.git("rev-parse", "--short", "HEAD")
        if after is not None and after.stdout.strip() != before.stdout.strip():
            self.log(f"Updated to {revision() or after.stdout.strip()}")

    def history(self):
        out = self.git("log", "--date=format:%d %b %H:%M", "--pretty=%h  %ad  %s", "-15")
        if out is None:
            self.log("History needs git installed and this folder set up as a clone of "
                     "Professor_Lauda (see README.md)")
            return
        self.log("Versions (newest first):")
        for line in out.stdout.splitlines():
            self.log("   " + line)

    def replay(self):
        coach = newest_coach()
        if coach is None:
            return
        start = Path.home() / "Documents" / "iRacing" / "telemetry"
        files = filedialog.askopenfilenames(title="Telemetry to replay", initialdir=start if start.exists() else HERE,
                                            filetypes=[("iRacing telemetry", "*.ibt")])
        if not files:
            return
        self.log(f"Replaying {len(files)} file(s) with {coach.name}...")

        def show():
            found = sorted((HERE / "replays").glob("*/logs/coach_*_summary.txt"), key=lambda p: p.stat().st_mtime)
            if found:
                os.startfile(found[-1])
        self.run_logged([python_exe(), str(coach), "--replay", *files], done=show)

    def summary(self):
        found = sorted((HERE / "logs").glob("coach_*_summary.txt"), key=lambda p: p.stat().st_mtime)
        if found:
            os.startfile(found[-1])
        else:
            self.log("No summary yet")

    # ------------------------------------------------------------------ voice
    def load_voices(self):
        names = ["Windows voice"] + sorted(p.stem for p in (HERE / "voices").glob("*.onnx"))
        self.voice_box["values"] = names
        choice = load_settings().get("voice") or {}
        if choice.get("engine") == "sapi":
            self.voice.set("Windows voice")
        else:
            model = choice.get("model")
            self.voice.set(model if model in names else (names[1] if len(names) > 1 else names[0]))
        self.speed.set(float(choice.get("speed", 1.0)))

    def save_voice(self):
        name = self.voice.get()
        if name == "Windows voice":
            save_settings({"voice": {"engine": "sapi"}})
        else:
            save_settings({"voice": {"engine": "piper", "model": name, "speed": round(self.speed.get(), 2)}})
        if self.running(self.coach):
            self.log("Voice saved: it changes the next time the coach starts")

    def test_voice(self):
        coach = newest_coach()
        if coach is None:
            return
        self.save_voice()
        self.log(f"Testing {self.voice.get()}...")
        self.run_logged([python_exe(), str(coach), "--say", SAMPLE])

    def setup_voice(self):
        self.log("Setting up the Piper voice (needs internet, a few minutes)...")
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
        self.run_logged([py, "-c", script], done=self.load_voices)

    def quit(self):
        if self.running(self.coach):
            self.log("The coach is still running: stop it first (or close its console window)")
            return
        if self.running(self.mover):
            (HERE / "stop.flag").write_text("stop", encoding="utf-8")
        self.root.destroy()


if __name__ == "__main__":
    Launcher().root.mainloop()
