"""app: from coach_rev4.6.py (rev 5.0 split)."""
from .base import *  # noqa: F401,F403
from .events import EVENTS
from .speech import SpeechArbiter, likely_lines
from .blackbox import Blackbox
from .config import (apply_level, car_profile, check_settings, load_json, save_driver_settings, save_json,
                     write_car_file)
from .corners import CornerTimer, LapRecorder
from .detectors import BrakeMonitor, SlideWatch, TrafficWatch
from .fuel import FuelMonitor
from .keys import Keys
from .apex import ApexCoach, ApexWatch, passes_from_ibt
from .locks import crossed, lock_report, lock_warnings, warn_points
from .overlay import Overlay
from .report import SessionReport
from .strategy import RaceStrategy, tyre_advice
from .reference import LiveReference, adopt_g61, load_reference
from .run import Run
from .telemetry import (PitWatch, describe_session, leader_now, race_length, read, session_kind, set_absent,
                        tank_litres)
from .textfmt import display_lap_time, spoken_delta, spoken_lap_time, spoken_reference_time
from .tyres import StintLog, TyreMonitor
from .voice import make_voice


def seed_apexes(car_key, track_key, reference, out):
    """Background: corner passes from the newest telemetry files of this car and track (rev 5.3)."""
    import irsdk
    folder = Path.home() / "Documents" / "iRacing" / "telemetry"
    try:
        files = [p for p in folder.glob(f"{car_key}_{track_key} *.ibt") if time.time() - p.stat().st_mtime > 300]
        files = sorted(files, key=lambda p: p.stat().st_mtime)[-APEX_SEED_FILES:]
    except OSError:
        return
    found = []
    for path in files:
        try:
            found += passes_from_ibt(path, reference, irsdk)
        except Exception as exc:
            print(f"Apex limits: {path.name} skipped ({exc})")
    if found:
        out.append(found)


def main():
    parser = argparse.ArgumentParser(description=f"iRacing coach, revision {REVISION}")
    parser.add_argument("--no-voice", action="store_true", help="log only, no speech")
    parser.add_argument("--rate", type=int, default=2, help="speech rate, -10 to 10 (default 2)")
    parser.add_argument("--no-overlay", action="store_true", help="run without the on-screen panel")
    parser.add_argument("--say", metavar="TEXT", help="say this with the voice in settings.json, then exit")
    parser.add_argument("--move-overlay", action="store_true",
                        help="drag the panel into place, then Ctrl+C to save")
    args = parser.parse_args()

    if args.say:                                  # voice test (the launcher's Test button)
        here = HERE
        settings = load_json(here / "settings.json", DEFAULT_SETTINGS)
        voice = make_voice(True, args.rate, int(settings.get("volume", 100)), settings, here)
        voice.say(args.say)
        voice.finish(15000)
        return
    try:
        import irsdk
    except ImportError:
        sys.exit("Missing the iRacing SDK library. Run:  pip install pyirsdk")

    here = HERE
    settings = check_settings(load_json(here / "settings.json", DEFAULT_SETTINGS))
    if settings.get("level") not in LEVELS:
        settings["level"] = DEFAULT_SETTINGS["level"]
    if settings.get("reference") == "session":
        settings["reference"] = "best"           # session best needs a lap first: start on the file
        print("Reference: starting on your lap on file (K for the others)")
    if not settings.get("margin_rev6"):          # rev 6.0: Andres's margin is 0.2 lap; the old default was 1.0
        settings["margin_rev6"] = True
        if settings.get("fuel_margin_laps") == 1.0:
            settings["fuel_margin_laps"] = FUEL_MARGIN_LAPS
            print(f"Fuel margin: {FUEL_MARGIN_LAPS} lap (was 1.0; change it in the launcher, Settings)")
        save_json(here / "settings.json", settings)
    voice = make_voice(not args.no_voice, args.rate, int(settings["volume"]), settings, here)
    if hasattr(voice, "prepare"):                # the fixed lines, made now so they play at once
        voice.prepare([TRAFFIC_TEXT, SLIDE_TEXT, "Agent ready", "Agent ready. Reference: pro lap", "Agent ready. Reference: best of each corner",
                       "Lap one. Practice brakes. Leave room", "Reset. Three laps of rhythm. No moves under braking",
                       "Tyres OK", "Muted", "Agent on", "Lap time on", "Lap time off"]
                      + [f"Volume {v}" for v in range(10, 101, 10)])
    stop_file = here / "stop.flag"
    try:
        stop_file.unlink()                       # an old request from a run that had already ended
    except OSError:
        pass
    closing = threading.Event()                  # the console window is closing
    cleaned = threading.Event()
    if os.name == "nt":
        try:
            handler_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)

            def on_console(event):
                if event in (2, 5, 6):           # window closed, log off, shut down
                    closing.set()
                    cleaned.wait(4.5)            # Windows ends the process when this returns
                    return 1
                return 0
            console_handler = handler_type(on_console)
            ctypes.windll.kernel32.SetConsoleCtrlHandler(console_handler, 1)
        except Exception:
            pass
    key_map = load_json(here / "keys.json", DEFAULT_KEYS)
    for name, action in DEFAULT_KEYS.items():        # new actions added in later versions
        if action not in key_map.values() and name not in key_map:
            key_map[name] = action
            save_json(here / "keys.json", key_map)
    keys = Keys(key_map)
    keys.start()
    overlay = None
    if not args.no_overlay:
        try:
            overlay = Overlay(settings, lambda: save_json(here / "settings.json", settings),
                              move=args.move_overlay)
        except Exception as exc:
            print(f"Overlay off ({exc}).")
    if args.move_overlay:
        if overlay is None:
            sys.exit("The overlay could not be started.")
        print("Drag the panel into place, then press Ctrl+C here to save.")
        try:
            while overlay.alive and not stop_file.exists():
                overlay.tick()
                time.sleep(0.02)
            try:
                stop_file.unlink()
            except OSError:
                pass
        except KeyboardInterrupt:
            pass
        keys.stop()
        save_json(here / "settings.json", settings)
        print(f"Saved: {settings['overlay']}")
        return
    monitor = BrakeMonitor()
    recorder = None
    if settings.get("reference") not in ("best", "ideal", "pro", "session"):
        settings["reference"] = "best"
    timer_file = None        # corner timer on the lap on file
    timer_ideal = None       # corner timer on the best of each corner, when that file exists
    ideal_reference = None
    timer_pro = None         # corner timer on another driver's lap (Garage 61), when that file exists
    pro_reference = None

    def mode_name():
        if damp_active and recorder is not None and recorder.best is not None:
            return "damp"
        return {"best": "file", "ideal": "ideal", "pro": "pro", "session": "session"}[settings["reference"]]

    def effective_mode():
        """The reference in use: your choice, or this session's best while the track is damp."""
        if damp_active and recorder is not None and recorder.best is not None:
            return "session"
        return settings["reference"]

    def apply_reference():
        """Point the corner timer at the chosen reference."""
        nonlocal timer
        if timer_file is None:
            return
        if settings["reference"] == "ideal" and timer_ideal is None:
            settings["reference"] = "best"
        if settings["reference"] == "pro" and timer_pro is None:
            settings["reference"] = "best"
        if effective_mode() == "pro":
            if timer is not timer_pro:
                timer_pro.reset()
            timer = timer_pro
            timer.use_file()
            return
        if effective_mode() == "ideal":
            if timer is not timer_ideal:
                timer_ideal.reset()
            timer = timer_ideal
            timer.use_file()
            return
        if timer is not timer_file:
            timer_file.reset()
        timer = timer_file
        if effective_mode() == "session":
            timer.use_lap(recorder.best if recorder else None)
        else:
            timer.use_file()

    def reference_text():
        if not connected:
            return ""
        if timer is None:
            if live_ref is not None:
                return f"BUILDING REF  {min(live_ref.clean_laps, live_ref.laps_needed)}/{live_ref.laps_needed}"
            return "NO REFERENCE LAP"
        if damp_active and (recorder is None or recorder.best is None):
            return "DAMP  no clean lap yet"
        if effective_mode() == "session":
            if recorder is None or recorder.best is None:
                return "REF SESSION  no lap yet"
            return f"{'DAMP' if damp_active else 'REF SESSION'}  {display_lap_time(recorder.best[0])[:-2]}"
        if settings["reference"] == "ideal" and ideal_reference is not None:
            return f"REF CORNERS  {display_lap_time(ideal_reference['lap_time'])[:-2]}"
        if settings["reference"] == "pro" and pro_reference is not None:
            return f"REF PRO  {display_lap_time(pro_reference['lap_time'])[:-2]}"
        return f"REF BEST  {display_lap_time(run.reference['lap_time'])[:-2]}"

    def speak(text, control=False, panel=None):
        if control:
            EVENTS.emit("say", text=text, speech_kind="control")
        voice.say(text, control)
        if overlay is not None and panel is not False:
            overlay.show(panel or text, quiet=voice.muted and not control, control=control)

    stint = StintLog()       # since leaving the pits: for the pit summary panel
    strategy = RaceStrategy()            # rev 6.0: fuel plan and push/ease advice in a race
    pit_watch = PitWatch()               # which cars have stopped, once a second
    report = SessionReport()             # this session against the earlier ones here
    lap_rows, lap_card = [], None        # corners of the lap in progress; the finished lap's card
    new_set = False                      # the tyre distance went back to zero

    def finish_report():
        """Close the report of the session that ends, and keep it for next time."""
        nonlocal report
        label = run.session
        laps = [row for row in run.laps if row[0] == label]
        if label and laps:
            try:
                now = report.run_data(laps, run.not_clean, track_wet, stint.incidents)
                if now is not None:
                    now["kind"] = report.kind
                if now is not None or len(laps) >= 3:
                    lines = report.lines(now)
                    run.report.append((label, lines))
                    EVENTS.emit("report", session=label, lines=lines, run=now)
                    report.save(now)
            except Exception as exc:
                run.notes.append(f"Session report failed: {exc}")
        report = SessionReport(report.path)
    warn_at = {}             # corner -> lap position of its warning (straight before it)
    warn_armed = {}          # corner -> "exit"/"entry" while it is being warned about
    warn_said = {}           # corner -> lap of the last warning
    traffic = TrafficWatch()
    slides = SlideWatch()
    brake_points = []        # (lap position, corner) where the reference brakes
    traffic_said_at, traffic_said_lap = -99.0, {}
    slide_said_at = -99.0
    prev_pct = None
    pit_entry_wear = None    # the wear iRacing showed on the way in (stale until the stall updates it)
    pit_card_measured = False
    quiet_through = 0        # race: no coaching cues up to and including this lap
    grid_said = False
    reset_said = False

    def measured_wear():
        """Wear iRacing reported in the stall on this pit visit, or None (the value it shows
        on the way in is the one from the last stop)."""
        if not on_pit_road or pit_entry_wear is None:
            return None
        now = live_wear_left()
        return now if now and now != pit_entry_wear else None

    def pit_card(title):
        data = stint.summary(run.reference["lap_time"] if run.reference else None)
        data["title"] = title
        try:
            found, kind = fuel_status()
            if kind == "Race" and found is not None and found[0] == "short":
                amount = re.search(r"[Aa]dd ([\d.]+ \w+)", found[1])
                data["fuel"] = f"add {amount.group(1)}" if amount else "fill up"
            elif kind != "Race":
                planned = start_fuel()
                if planned is not None:
                    data["race_fuel"] = planned[1].replace("\n", ", ").lower().removeprefix("race ")
        except Exception:
            pass
        try:                                         # against the last run here (rev 6.0)
            now = report.run_data([r for r in run.laps if r[0] == run.session], run.not_clean, track_wet, None)
            before = [r for r in report.history if r.get("kind") == report.kind and bool(r.get("wet")) == track_wet]
            if now is not None and before:
                gap = now["usual"] - before[-1]["usual"]
                data["progress"] = (f"last run: usual lap {gap:+.2f} s, {now['offs']} wide exits",
                                    "good" if gap <= 0 else "warn")
        except Exception:
            pass
        left = measured_wear()
        if left is None and wearm is not None:
            try:
                left = wearm.left()
            except Exception:
                left = None
        data["left"] = left
        return data

    def racing_now(on_track):
        return bool(connected and on_track and settings.get("race_panel", True) and not voice.muted
                    and run.session.startswith("Race"))

    def race_strip():
        """What the small panel shows during a race."""
        try:
            fuel_status()
            plan = race_plan_now(last_lap)
            advice = tyre_advice(tyres, wearm, track_wet, fuel.last_to_go)
            return strategy.strip(last_lap, plan, advice, words,
                                  finished=(read(ir, "SessionState", 0) or 0) >= SESSION_CHECKERED)
        except Exception:
            return None

    def lap_card_data(card, seconds, dirty):
        """The finished lap for the overlay: time, gap, a bar per corner and the one to work on."""
        data = dict(lap=card["lap"], time=seconds, dirty=dirty,
                    corners=[(name, delta) for name, delta, _ in card["corners"]])
        if card["against"]:
            data["gap"] = seconds - card["against"][1]
            data["against"] = f"against {card['against'][0]}, {display_lap_time(card['against'][1])[:-1]}"
        timed = [(delta, name, short) for name, delta, short in card["corners"] if delta is not None]
        if timed and max(timed, key=lambda x: x[0])[0] >= FOCUS_MIN_S:
            delta, name, short = max(timed, key=lambda x: x[0])
            data["worst"] = name
            data["fix"] = f"{name}: {short}" if short else f"{name}: +{delta:.2f}"
        return data

    def tyre_card():
        state, text, panel, line = tyres.read()
        n = dict(getattr(tyres, "numbers", {}) or {})
        data = dict(state=state if not getattr(tyres, "wet", False) or state == "going_off" else "wet",
                    age=n.get("age", tyres.age), slide=n.get("slide"), ratio=n.get("ratio"), grip=n.get("grip"))
        if wearm is not None:
            try:
                data["left"] = wearm.left()
                data["rate"] = wearm.per_lap() or {}
                data["calibrated"] = wearm.calibrated
                to_go = fuel.last_to_go if run.session.startswith("Race") else None
                if to_go and data["rate"]:
                    data["flag"] = {c: data["left"][c] - data["rate"].get(c, 0.0) * to_go for c in data["left"]}
            except Exception:
                pass
        stall = measured_wear()
        if stall:
            data["left"], data["measured"] = stall, True
        worst = None
        if data.get("left"):
            vals = data["left"]
            if max(vals.values()) - min(vals.values()) >= 0.3:       # only when one tyre stands out
                worst = min(vals, key=vals.get)
        word = {"ok": "Tyres OK", "pushing": "Tyres: pushing hard", "wet": "Tyres: wet",
                "wait": "Tyres: too early to read"}.get(data["state"])
        spoken = text if data["state"] == "going_off" else word
        if worst:
            spoken += f". {tyre_model.NAMES[worst].capitalize()} most worn"
        return data, spoken, line

    last_cue = None          # last coaching cue spoken, for the repeat key
    last_press = {}          # action -> time, to ignore key auto-repeat
    run = Run(here / "logs")
    run_keys = None          # (car, track) this run's summary is about
    lock_warn = {}           # corner -> wheel that locked there last time (from the .ibt)
    lock_warn_said = {}      # corner -> reminders this run
    lock_warn_lap = {}       # corner -> lap of the last reminder
    apexes = apex_watch = apex_ref = None        # rev 5.3: apex limits learned from your own passes
    apex_said, apex_good, apex_praised, apex_inc = {}, [], set(), None
    apex_seeds = []          # passes read from older telemetry files, ready to be merged
    next_stop_check = 0.0
    ir = irsdk.IRSDK()
    EVENTS.clock = lambda: read(ir, "SessionTime") if connected else None

    connected = False
    cue_on = lambda key: bool(settings.get(key, True))
    timer = None
    last_lap = None
    prev_lap_time = None
    voice_ready_for = None   # the reference and limits the garage clips were asked for
    pending = None           # (lap just finished, time we crossed, lap time before crossing)
    was_on_track = False
    to_say = SpeechArbiter(lambda text: speak(text), voice.speaking,
                           int(settings.get("coach_cues_per_lap", 0) or 0))   # rev 5.0: one queue, priorities
    def wrap_up():
        """Write the summary of this run (also when the car or track changes mid-run)."""
        finish_report()
        try:
            fuel.save(run.track)
        except Exception as exc:
            run.notes.append(f"Fuel numbers not saved: {exc}")
        if hasattr(voice, "report"):
            run.notes.append(voice.report())
        if getattr(run, "warnings", 0):
            run.notes.append(f"Warnings before problem corners: {run.warnings}")
        if to_say.dropped or to_say.held:
            run.notes.append(f"Speech: {to_say.dropped} lines dropped (too late or repeated), "
                             f"held in braking {to_say.held} ticks")
        if getattr(run, "traffic_calls", 0) or getattr(run, "traffic_silent", 0):
            run.notes.append(f"Car-ahead calls: {getattr(run, 'traffic_calls', 0)}"
                             + (f", {run.traffic_silent} more not said (coach not on level 2)"
                                if getattr(run, "traffic_silent", 0) else ""))
        if apexes is not None:
            lines = apexes.report()
            for line in lines:
                run.notes.append("Apex limit, " + line)
            if not lines and apexes.passes:
                run.notes.append("Apex limits: none (no corner where your off passes are clearly faster at the apex)")
            try:
                apexes.save(run.track)
            except Exception as exc:
                run.notes.append(f"Apex passes not saved: {exc}")
        if getattr(run, "slides", 0):
            run.notes.append(f"Slides (rear stepping out 0.2 s+): {run.slides}, with the brake on in "
                             f"{getattr(run, 'slide_brakes', 0)}")
        if live_ref is not None and live_ref.built_time is None and live_ref.clean_laps >= 2 \
                and live_ref.best is not None:
            try:                                      # short session: keep what there is for next time
                live_ref.build()
                run.notes.append(f"Reference saved at the end from {live_ref.clean_laps} clean laps: "
                                 f"{display_lap_time(live_ref.built_time)} ({live_ref.path.name})")
            except Exception as exc:
                run.notes.append(f"Reference save failed: {exc}")
        elif live_ref is not None and live_ref.better_than_built():
            try:
                old_time = live_ref.built_time
                live_ref.archive_old()
                live_ref.build()
                run.notes.append(f"Reference file updated at the end: {display_lap_time(old_time)} -> "
                                 f"{display_lap_time(live_ref.built_time)} (corner names kept)")
            except Exception as exc:
                run.notes.append(f"Reference update failed: {exc}")
        if fuel.rate() is not None:
            run.notes.append(f"Fuel use: {fuel.rate():.3f} litres per lap (mean of the last green laps)"
                             + (f", stop costs {fuel.known['stop_loss']:.0f} s" if fuel.known.get("stop_loss") else ""))
        for stop_lap, age, values in tyres.wear_log:
            run.notes.append(f"Tyre wear read in the pits, lap {stop_lap} ({age} laps on the set): "
                             f"LF {values[0]}%  RF {values[1]}%  LR {values[2]}%  RR {values[3]}% left")
        if lock_warn_said:
            run.notes.append("Lock-up reminders before corners: "
                             + ", ".join(f"{k} x{n}" for k, n in lock_warn_said.items()))
        corners = set(off_counts) | set(wide_counts) | {w for w, ev in limit_laps.items()
                                                         if any(part == "exit" for _, part in ev)}
        if corners:
            rows = []
            for w in corners:
                laps_off = len({l for l, part in limit_laps.get(w, []) if part == "exit"})
                rows.append((laps_off, off_counts.get(w, 0), wide_counts.get(w, 0), w))
            rows.sort(reverse=True)
            run.notes.append("Exit report (this session): " + "; ".join(
                f"{w}: wheels off on the exit {a} lap{'s' if a != 1 else ''}, offs of 1 s+ {b}, "
                f"wide on the throttle {c}" for a, b, c, w in rows))
            worst = rows[0][0]
            offs = sum(b for _, b, _, _ in rows)
            run.notes.append(f"Sprint-1 check (exits): offs of 1 s+ {offs}, worst corner wheels off on {worst} "
                             f"laps -> {'PASS' if offs == 0 and worst <= 2 else 'not yet'} "
                             f"(pass: 0 offs and no corner off on more than 2 laps, in a race)")
        if limit_laps:
            counts = {}
            for where, events in limit_laps.items():
                for _, part in events:
                    counts[f"{where} {part}"] = counts.get(f"{where} {part}", 0) + 1
            run.notes.append("Track limits (wheels off 0.3 s or more, with or without an incident): "
                             + ", ".join(f"{k} x{n}" for k, n in sorted(counts.items(), key=lambda i: -i[1])))
        try:
            run.notes.append(f"Tyres at the end: {tyres.read()[3]}")
        except Exception:
            pass
        if wearm is not None:
            try:
                run.notes.append(f"Tyre wear at the end (model): {wear_text()[2]}")
            except Exception:
                pass
        if closing.is_set():
            run.notes.append("Window closed: tyre model refit left for the next run")
        if tyre_model is not None and car_key_seen and not closing.is_set():
            try:
                print("Updating the tyre wear model from new telemetry files...")
                tyre_model.update(here / "cars", car_key_seen, log=lambda m: (print(m), run.notes.append(m)))
            except Exception as exc:
                run.notes.append(f"Tyre model update failed: {exc}")
        if run_keys is not None and not closing.is_set():
            try:
                lock_report(here, run_keys[0], run_keys[1], run.reference, run.started, irsdk,
                            lambda m: (print(m), run.notes.append(m)))
            except Exception as exc:
                run.notes.append(f"Lock-up check failed: {exc}")
        print()
        print(run.close())
        print()
        print(f"Corner log: {run.csv_path}")
        print(f"Summary:    {run.summary_path}")

    ticks = 0
    stint_laps = 0           # laps completed since leaving the pits
    lap_losses = []          # (loss, corner, short cause) for the lap in progress
    drop_wrap = False        # the first piece after the out lap's line crossing started on the out lap
    crossed_line = False
    last_incidents = None    # incident count on the previous tick
    session_ready = False    # track and car known, reference looked up
    next_session_try = 0.0
    waiting_note = False
    session_bests = 0        # clean session-best laps so far; the first one is not announced
    off_since = None         # when the car left the racing surface
    short_off = None         # (time, lap position, lap) when the car left the surface, for track limits
    limit_laps = {}          # corner -> [(lap, "entry"/"exit")] with wheels off 0.3 s or more
    limit_calls = {}         # corner -> lap of the last track-limits call
    blackbox = Blackbox()    # last 30 s of driving, for the "what went wrong" key
    explain_at = None        # (time, lap) to write the explanation of an incident to the log
    fuel = FuelMonitor()
    try:
        fuel.margin = max(0.0, float(settings.get("fuel_margin_laps", FUEL_MARGIN_LAPS)))
    except (TypeError, ValueError):
        fuel.margin = FUEL_MARGIN_LAPS
    tyres = TyreMonitor()
    was_on_pit_road = False
    odometer = None          # tyre odometer at the last check, to see a new set after a stop
    stall_wear = None        # most worn tyre read while on pit road
    var_last, var_calls = -99, {}   # throttle-consistency calls: last lap, and per corner
    off_counts = {}          # offs per corner this session
    wide_counts = {}         # exits run wide on the throttle, per corner, this session
    wide_calls = {}          # corner -> lap of the last "running wide" warning
    wearm = None             # live tyre wear estimate (tyre_model.WearLive)
    car_key_seen = None      # the car driven, for the tyre model update at the end
    wear_model = None        # its fitted numbers, cars/<car>_tyre_model.json
    wear_call_lap = -99      # last "working the tyres harder" call
    wear_dirty = False       # trouble on this lap: not a baseline lap

    def live_wear_left():
        """Wear left per tyre as iRacing last reported it (only updated in the pit stall)."""
        vals = [read(ir, f"{w}wear{s}") for w in ("LF", "RF", "LR", "RR") for s in "LMR"]
        if any(v is None for v in vals):
            return None
        return {c: sum(vals[i * 3:i * 3 + 3]) / 3 * 100 for i, c in enumerate(("LF", "RF", "LR", "RR"))}

    def wear_text(model_line=False):
        """Spoken text and panel for the wear estimate."""
        left = wearm.left()
        worst = min(left, key=left.get)
        rate = wearm.per_lap()
        name = tyre_model.NAMES[worst]
        text = f"Wear estimate: {name} {left[worst]:.0f} percent"
        if rate:
            text += f", {rate[worst]:.1f} a lap"
        if not wearm.calibrated:
            text += ". New track, model not calibrated yet"
        panel = "WEAR EST\n" + " ".join(f"{c} {left[c]:.0f}" for c in ("LF", "RF", "LR", "RR"))
        line = "wear estimate " + " ".join(f"{c} {left[c]:.1f}" for c in ("LF", "RF", "LR", "RR")) + \
            ("" if not rate else "; per lap " + " ".join(f"{c} {rate[c]:.2f}" for c in rate)) + \
            ("" if wearm.calibrated else "; track factor not calibrated")
        return text, panel, line
    track_wet = False        # the reference in use is the wet one
    tc_seen = None           # traction control setting last noted
    damp_active = False      # damp track, not declared wet: coaching against this session's best
    damp_manual = False      # K pressed while damp: the driver's choice stands for this session
    dry_lines = 0            # line crossings at "dry" since damp mode started
    session_num = None       # iRacing SessionNum now running
    wet_since = None         # when the declared-wet flag last changed

    live_ref = None          # builds a reference on a track that has none

    def use_reference(reference, live_length):
        """Start coaching against this reference: corner timer, session-best recorder, tyre read."""
        run.reference = reference
        new_timer = CornerTimer(reference, advance_s=float(settings.get("cue_advance_s", 0.0)),
                                track_length_m=live_length)
        apply_level(new_timer, settings["level"])
        new_recorder = LapRecorder(new_timer.grid) if new_timer.grid else None
        run.ref_modes.append(mode_name())
        corners = [seg["name"] for seg in reference["segments"] if seg.get("kind") != "straight"]
        print(f"Reference: {display_lap_time(reference['lap_time'])} from {reference['source']}, "
              f"{len(corners)} corners: {', '.join(corners)}")
        return new_timer, new_recorder, TyreMonitor(reference, live_length)

    def race_to_go(laps_remain):
        """Laps to go in a race. When the fuel doesn't reach the finish, the stops still to come (yours,
        and the leader's when he hasn't stopped) are counted: they take time off the clock (rev 6.0)."""
        remain, pct = read(ir, "SessionTimeRemain"), read(ir, "LapDistPct", 0.0)
        leader = leader_now(ir)
        to_go, fuel.more = fuel.forecast(remain, laps_remain, pct, leader)
        level, rate = read(ir, "FuelLevel"), fuel.rate()
        if to_go is None or level is None or rate is None or laps_remain:
            return to_go
        short = level / rate - to_go < -1.0
        if short or strategy.stops:
            to_go, fuel.more = fuel.forecast(remain, laps_remain, pct, leader,
                                             my_loss=fuel.stop_loss() if short else 0.0,
                                             leader_loss=fuel.stop_loss() if pit_watch.leader_to_stop() else 0.0)
        return to_go

    def race_plan_now(lap):
        """The fuel plan at this moment of a race, or None."""
        level, rate = read(ir, "FuelLevel"), fuel.rate()
        if fuel.last_to_go is None or level is None or rate is None:
            return None
        return strategy.plan(lap or 0, level, fuel.last_to_go, fuel.more, rate, fuel.margin, tank_litres(ir))

    def words(litres):
        return fuel.amount(litres, read(ir, "DisplayUnits", 1) == 1)

    def start_fuel():
        """(spoken, panel) for the race of this event: start fuel and stops, or None (rev 6.0)."""
        length = race_length(ir)
        if length is None:
            return None
        seconds, laps, faster = length
        plan = fuel.race_plan(seconds, laps, tank_litres(ir), faster)
        if plan is None:
            return None
        count = f"{plan['laps']} laps" + (", maybe one more" if plan["more"] else "")
        if plan["stops"]:
            text = f"Race: {count}. {'One stop' if plan['stops'] == 1 else str(plan['stops']) + ' stops'}. Start full"
            return text, f"RACE {plan['laps']}{'+' if plan['more'] else ''} LAPS\nSTART FULL, {plan['stops']} STOP"
        return (f"Race: {count}, no stop. Start with {words(plan['litres'])}",
                f"RACE {plan['laps']}{'+' if plan['more'] else ''} LAPS\nSTART {words(plan['litres']).upper()}")

    def fuel_status():
        kind, limit = session_kind(ir)
        to_go = None
        finished = kind == "Race" and (read(ir, "SessionState", 0) or 0) >= SESSION_CHECKERED
        started = (read(ir, "SessionState", 4) or 0) >= 4       # before the start the clock is another one
        if not started or kind != "Race":
            fuel.more = False
        if kind == "Race" and not finished and started:
            laps_remain = read(ir, "SessionLapsRemainEx") if limit else None
            to_go = race_to_go(laps_remain)
        fuel.last_to_go = to_go
        return fuel.status(read(ir, "FuelLevel"), to_go, tank_litres(ir),
                           metric=read(ir, "DisplayUnits", 1) == 1, finished=finished), kind

    def pit_menu_wrong():
        """Litres set for the next stop (pit menu or iRacing's auto fuel) when that is not what the race
        needs: too little, or more than a litre too much. Else None."""
        need = fuel.need(read(ir, "FuelLevel"), fuel.last_to_go)
        planned = read(ir, "PitSvFuel")
        if need is None or planned is None or need <= 0.1 or not read(ir, "dpFuelFill", 1):
            return None
        tank = tank_litres(ir)
        if tank:
            need = min(need, tank - (read(ir, "FuelLevel") or 0.0))
        return None if -PIT_SET_SHORT_L <= planned - need <= PIT_SET_OVER_L else planned

    print(f"iRacing Coach rev {REVISION}")
    print("Waiting for iRacing... (Ctrl+C to stop)")
    try:
        while True:
            t0 = time.perf_counter()
            HEARTBEAT[0], HEARTBEAT[1] = time.time(), True
            if closing.is_set():
                raise KeyboardInterrupt
            if t0 >= next_stop_check and stop_file.exists():
                try:
                    stop_file.unlink()
                except OSError:
                    pass
                print("Stop requested by the launcher")
                raise KeyboardInterrupt
            launcher_actions = []
            if t0 >= next_stop_check:
                next_stop_check = t0 + 1.0
                command_file = here / "command.flag"      # rev 5.1: buttons in the launcher (Mute)
                if command_file.exists():
                    try:
                        launcher_actions = command_file.read_text(encoding="utf-8").split()
                        command_file.unlink()
                    except OSError:
                        launcher_actions = []

            for action in [*keys.poll(), *launcher_actions]:
                if action in ONE_PRESS_ACTIONS:
                    if t0 - last_press.get(action, 0.0) < 0.4:
                        continue
                    last_press[action] = t0
                if action in ("volume_up", "volume_down"):
                    voice.set_volume(voice.volume + (10 if action == "volume_up" else -10))
                    settings["volume"] = voice.volume
                    speak(f"Volume {voice.volume}", control=True)
                elif action in ("level_up", "level_down"):
                    step = 1 if action == "level_up" else -1
                    settings["level"] = max(1, min(5, settings["level"] + step))
                    for each in {id(t): t for t in (timer, timer_file, timer_ideal, timer_pro) if t is not None}.values():
                        apply_level(each, settings["level"])
                    speak(f"Level {settings['level']}, {LEVEL_NAMES[settings['level']]}", control=True)
                elif action == "mute":
                    voice.muted = not voice.muted
                    speak("Muted" if voice.muted else "Agent on", control=True)
                elif action == "status":
                    speak(f"Level {settings['level']}, volume {voice.volume}"
                              f"{', muted' if voice.muted else ''}", control=True)
                elif action == "repeat":
                    speak(last_cue or "No cue yet", control=True)
                elif action == "bb_check":
                    text, short, detail = monitor.verdict()
                    print(f"  [brake bias] {detail}")
                    run.notes.append(f"Brake bias check: {text}  ({detail})")
                    speak(text, control=True, panel=short)
                elif action == "reference":
                    if timer is None:
                        speak("No reference lap for this track", control=True, panel="NO REFERENCE LAP")
                        continue
                    was_damp = damp_active and recorder is not None and recorder.best is not None
                    if damp_active:
                        damp_active, damp_manual = False, True
                        run.notes.append(f"Damp mode off (K pressed), lap {last_lap}")
                    order = ["best"] + (["ideal"] if timer_ideal is not None else []) + \
                        (["pro"] if timer_pro is not None else []) + ["session"]
                    now = settings["reference"] if settings["reference"] in order else "best"
                    if was_damp:
                        now = "session"              # K moves on from what was in use: the session best
                    settings["reference"] = order[(order.index(now) + 1) % len(order)]
                    apply_reference()
                    run.ref_modes.append(mode_name())
                    lap_losses = []          # this lap's corners were measured against the old reference
                    if settings["reference"] == "best":
                        text = f"Reference: best lap, {spoken_reference_time(run.reference['lap_time'])}"
                        panel = "REF: BEST LAP"
                    elif settings["reference"] == "ideal":
                        text = (f"Reference: best of each corner, "
                                f"{spoken_reference_time(ideal_reference['lap_time'])}")
                        panel = "REF: BEST CORNERS"
                    elif settings["reference"] == "pro":
                        text = (f"Reference: {pro_reference.get('driver', 'pro lap')}, "
                                f"{spoken_reference_time(pro_reference['lap_time'])}")
                        panel = "REF: PRO LAP"
                    elif recorder is not None and recorder.best is not None:
                        text = f"Reference: session best, {spoken_reference_time(recorder.best[0])}"
                        panel = "REF: SESSION BEST"
                    else:
                        text = "Reference: session best. No lap yet."
                        panel = "REF: SESSION BEST\nno lap yet"
                    run.notes.append(text)
                    speak(text, control=True, panel=panel)
                elif action == "tyres":
                    data, text, line = tyre_card()
                    if wearm is not None:
                        try:
                            line = f"{line}; {wear_text()[2]}"
                        except Exception:
                            pass
                    print(f"  [tyres] {line}")
                    run.notes.append(f"Tyres (key), lap {last_lap if last_lap is not None else lap}: {line}")
                    speak(text, control=True, panel=False)
                    if overlay is not None:
                        overlay.card("tyres", data, hold_s=10.0)
                elif action == "fuel":
                    found, kind = fuel_status() if connected else (None, "")
                    planned = start_fuel() if connected and kind != "Race" else None
                    if planned is not None:              # practice and qualifying: fuel for the race start
                        run.notes.append(f"Race fuel (key), lap {last_lap}: {planned[0]}")
                        speak(planned[0], control=True, panel=planned[1])
                        continue
                    if found is None:
                        speak("Fuel: not enough laps yet", control=True, panel="FUEL\nnot enough laps")
                        continue
                    state, text, panel = found
                    run.notes.append(f"Fuel (key), lap {last_lap}: {text}")
                    speak(text, control=True, panel=panel)
                elif action == "what_went_wrong":
                    found = blackbox.explain(run.reference if timer is not None else None)
                    if found is None:
                        speak("Nothing found in the last 30 seconds", control=True, panel="NOTHING FOUND\nlast 30 s")
                        continue
                    text, panel, line = found
                    print(f"  [what went wrong] {line}")
                    run.notes.append(f"What went wrong (key), lap {last_lap}: {line}")
                    last_cue = text
                    speak(text, control=True, panel=panel)
                elif action == "lap_time":
                    settings["lap_time"] = not settings["lap_time"]
                    speak("Lap time on" if settings["lap_time"] else "Lap time off", control=True)
                else:
                    continue
                if action not in ("status", "repeat", "mute", "bb_check", "what_went_wrong", "tyres", "fuel"):
                    save_driver_settings(here / "settings.json", settings)

            if connected and not (ir.is_initialized and ir.is_connected):
                connected = False
                session_ready = False
                timer = None
                recorder = None
                monitor = BrakeMonitor()
                last_lap = prev_lap_time = pending = None
                session_num = None
                was_on_track = False
                blackbox.clear()
                explain_at = None
                to_say.clear()
                ir.shutdown()
                print("iRacing disconnected. Waiting...")
            elif not connected and ir.startup() and ir.is_initialized and ir.is_connected:
                connected = True
                session_ready = False
                next_session_try = 0.0
                stint_laps = 0

            # iRacing can connect before it publishes the track and car; keep asking
            if connected and not session_ready and time.perf_counter() >= next_session_try:
                next_session_try = time.perf_counter() + 1.0
                details = describe_session(ir)
                if details[2] == "unknown" or details[3] == "unknown":
                    if not waiting_note:
                        print("Connected. Waiting for iRacing to report the track and car...")
                        waiting_note = True
                else:
                    session_ready, waiting_note = True, False
                    new_keys = (details[3], details[2])
                    if run_keys is not None and new_keys != run_keys and (run.laps or run.sessions):
                        print(f"Car or track changed: writing the summary for {run.car} at {run.track}")
                        HEARTBEAT[1] = False
                        wrap_up()
                        HEARTBEAT[0], HEARTBEAT[1] = time.time(), True
                        run = Run(here / "logs")
                        limit_laps, limit_calls, off_counts, wide_counts, wide_calls = {}, {}, {}, {}, {}
                        fuel = FuelMonitor()
                        strategy.reset()
                        report, odometer, new_set = SessionReport(), None, False
                        try:
                            fuel.margin = max(0.0, float(settings.get("fuel_margin_laps", FUEL_MARGIN_LAPS)))
                        except (TypeError, ValueError):
                            fuel.margin = FUEL_MARGIN_LAPS
                        tyres = TyreMonitor()
                        stint.start(None)
                        warn_at.clear()
                        warn_armed, warn_said = {}, {}
                        lock_warn_said, lock_warn_lap = {}, {}
                        brake_points.clear()
                        apexes = apex_watch = apex_ref = None
                        apex_said, apex_good, apex_praised = {}, [], set()
                        traffic_said_lap = {}
                        session_bests, odometer, stall_wear = 0, None, None
                        var_last, var_calls = -99, {}
                        live_ref = None
                    run_keys = new_keys
                    run.track, run.car, track_key, car_key = details
                    EVENTS.emit("car_track", car=run.car, track=run.track, car_key=car_key, track_key=track_key)
                    lock_warn = lock_warnings(here, car_key, track_key)
                    if lock_warn:
                        line = "Lock-up reminders this run: " + ", ".join(f"{k} ({w})" for k, w in lock_warn.items())
                        print(line)
                        run.notes.append(line)
                    if car_key_seen != car_key or fuel.path is None:
                        fuel.open(here / "cars" / f"{car_key}_{track_key}_fuel.json")
                    if report.path is None:
                        report = SessionReport(here / "cars" / f"{car_key}_{track_key}_history.json")
                    car_key_seen = car_key
                    print(f"Connected. Track: {run.track}   Car: {run.car}")
                    try:
                        names = sorted(ir.var_headers_names or [])
                        set_absent(names)            # rev 5.3: don't keep asking for channels it doesn't send
                        (here / "logs" / "live_channels.txt").write_text("\n".join(names) + "\n", encoding="utf-8")
                    except Exception:
                        pass
                    profile = car_profile(here / "cars", car_key)
                    if write_car_file(here / "cars", car_key, profile):
                        print(f"Car notes written to cars\\{car_key}.json (edit there)")
                    cue_on = lambda key: bool(profile.get(key, settings.get(key, True)))
                    monitor = BrakeMonitor(profile)
                    has_abs_control = read(ir, "dcABS") is not None
                    has_tc_control = read(ir, "dcTractionControl") is not None
                    steer_max = read(ir, "SteeringWheelAngleMax")
                    CAR.update(key=car_key,
                               abs=profile["abs"] if profile.get("abs") is not None else has_abs_control,
                               tc=profile["tc"] if profile.get("tc") is not None else has_tc_control,
                               steer_scale=(steer_max / REF_STEER_MAX) if steer_max and steer_max > 1 else 1.0)
                    run.car_info = (f"ABS {'yes' if CAR['abs'] else 'no'}, TC {'yes' if CAR['tc'] else 'no'}, "
                                    f"steering lock {steer_max or 0:.2f} rad")
                    tc_seen = read(ir, "dcTractionControl") if CAR["tc"] else None
                    if tc_seen is not None:
                        run.notes.append(f"TC {tc_seen:g} at the start")
                    print(f"Car: {profile.get('name', car_key)} ({run.car_info})"
                          + ("" if car_key in CAR_PROFILES or (here / "cars" / f"{car_key}.json").exists()
                             else " - no car notes yet, using what the car reports"))
                    track_wet = bool(read(ir, "WeatherDeclaredWet", False))
                    if tyre_model is not None:
                        try:
                            if wearm is None or wearm.track != track_key:
                                wear_model = tyre_model.load_model(here / "cars", car_key)
                                if not (here / "cars" / f"{car_key}_tyre_model.json").exists():
                                    raise LookupError(f"no wear model for this car yet (needs 3 stints "
                                                      f"with wear reads)")
                                wearm = tyre_model.WearLive(wear_model, track_key, track_wet,
                                                            tyre_model.car_constants(here / "cars", car_key))
                                known, distance = live_wear_left(), read(ir, "LFodometer")
                                if known and (distance is None or distance >= tyre_model.NEW_SET_M):
                                    wearm.anchor(known)      # else a new set: the wear shown is the old one's
                                mae = wear_model.get("mae")
                                print(f"Tyre wear model: {wear_model.get('stints', 0)} stints"
                                      + (f", about +/-{mae:.1f} % per stint" if mae else "")
                                      + ("" if wearm.calibrated else ", new track (not calibrated)"))
                            else:
                                wearm.set_wet(track_wet)
                        except Exception as exc:
                            print(f"Tyre wear model off: {exc}")
                            run.notes.append(f"Tyre wear model off: {exc}")
                            wearm = None
                    ref_key = track_key + ("_wet" if track_wet else "")
                    timer = timer_file = timer_ideal = ideal_reference = live_ref = None
                    timer_pro = pro_reference = None
                    try:
                        for line in adopt_g61(here / "references", car_key, track_key,
                                              ir["WeekendInfo"]["TrackDisplayName"],
                                              ir["WeekendInfo"].get("TrackConfigName")):
                            print(f"Garage 61 lap matched to this track: {line}")
                            run.notes.append(f"Garage 61 lap matched to this track: {line}")
                    except Exception as exc:
                        print(f"Garage 61 match skipped: {exc}")
                    reference, ref_path = load_reference(here / "references", car_key, ref_key)
                    if track_wet:
                        print(f"Track declared wet: using the wet reference ({ref_path.name})")
                        run.notes.append("Track declared wet: wet reference "
                                         + (f"{display_lap_time(reference['lap_time'])}" if reference
                                            else "to be built live from your clean laps"))
                    try:
                        live_length = float(str(ir["WeekendInfo"]["TrackLength"]).split()[0]) * 1000
                    except Exception:
                        live_length = None
                    if reference:
                        timer, recorder, tyres = use_reference(reference, live_length)
                        timer_file = timer
                        if not track_wet:
                            ideal_reference, _ = load_reference(here / "references", car_key, track_key + "_ideal")
                        if ideal_reference:
                            timer_ideal = CornerTimer(ideal_reference,
                                                      advance_s=float(settings.get("cue_advance_s", 0.0)),
                                                      track_length_m=live_length)
                            apply_level(timer_ideal, settings["level"])
                            print(f"Best of each corner: {display_lap_time(ideal_reference['lap_time'])} "
                                  f"(key K to switch to it)")
                        if not track_wet:
                            pro_reference, _ = load_reference(here / "references", car_key, track_key + "_pro")
                        if pro_reference:
                            timer_pro = CornerTimer(pro_reference,
                                                    advance_s=float(settings.get("cue_advance_s", 0.0)),
                                                    track_length_m=live_length)
                            apply_level(timer_pro, settings["level"])
                            line = (f"Pro reference: {pro_reference.get('driver', '?')}, "
                                    f"{display_lap_time(pro_reference['lap_time'])} (key K to switch to it)")
                            print(line)
                            run.notes.append(line)
                        apply_reference()
                        if was_on_track:
                            to_say.append((0.0, "Reference loaded"))
                        # rev 2.8: watch for a clean lap faster than the file, and move the file to it
                        live_ref = LiveReference(here / "references", car_key, ref_key,
                                                 reference.get("track_length_m")
                                                 or (round(live_length) if live_length else None), 0,
                                                 names_key=track_key)
                        live_ref.built_time = float(reference["lap_time"])
                        live_ref.upgrade = True
                    else:
                        live_ref = LiveReference(here / "references", car_key, ref_key,
                                                 round(live_length) if live_length else None,
                                                 int(settings.get("auto_reference_laps_wet", WET_REF_LAPS))
                                                 if track_wet else
                                                 int(settings.get("auto_reference_laps", AUTO_REF_LAPS)),
                                                 names_key=track_key)
                        print(f"No reference file at {ref_path}. Building one from your first "
                              f"{live_ref.laps_needed} clean laps.")
                        kind = "wet reference" if track_wet else "reference for this track"
                        to_say.append((time.perf_counter() + 3.0,
                                       f"No {kind}. Building one from your first "
                                       f"{live_ref.laps_needed} clean laps"))

            if not connected:
                voice.pump()
                if overlay is not None:
                    overlay.status(False, False, voice.muted, settings["level"], voice.volume, "")
                    overlay.tick(voice.speaking())
                time.sleep(0.05)
                continue

            ir.freeze_var_buffer_latest()      # waits for the sim's next 60 Hz update
            race_over = run.session.startswith("Race") and (read(ir, "SessionState", 0) or 0) >= SESSION_CHECKERED
            now_num = read(ir, "SessionNum")
            if now_num is not None and now_num != session_num:
                if session_num is not None or run.session:
                    finish_report()
                label = run.start_session(session_kind(ir)[0], now_num)
                report.kind = "Race" if label.startswith("Race") else "Practice"
                strategy.reset()
                pit_watch.reset()
                fuel.grid_fuel = fuel.in_stop = fuel.line_time = None
                lap_rows, lap_card = [], None
                if session_num is not None:
                    print(f"New session: {label}")
                    # lap numbers start again, and the last session's best is not this one's
                    if recorder is not None:
                        recorder.best = None
                        recorder.interrupt()
                    fuel.restart()
                    var_last, var_calls, wide_calls, wear_call_lap = -99, {}, {}, -99
                    limit_laps, limit_calls = {}, {}
                    off_counts, wide_counts = {}, {}
                    stint.start(read(ir, "PlayerCarMyIncidentCount"))
                    warn_armed, warn_said, quiet_through = {}, {}, 0
                    grid_said = reset_said = False
                    if overlay is not None:
                        overlay.clear_card()
                    session_bests = 0
                    damp_manual, dry_lines = False, 0
                    lap_losses = []
                    for t in (timer_file, timer_ideal, timer_pro):
                        if t is not None:
                            t.new_session()
                    if timer is not None:
                        apply_reference()
                session_num = now_num
            on_track = bool(read(ir, "IsOnTrack", False))
            on_pit_road = bool(read(ir, "OnPitRoad", False))
            lap = read(ir, "Lap")
            lap_time = read(ir, "LapLastLapTime", -1.0)
            speed = read(ir, "Speed", 0.0)

            if on_track and run.session.startswith("Race"):
                if (read(ir, "SessionState", 0) or 0) in (2, 3):
                    fuel.grid(read(ir, "FuelLevel"))
                if ticks % 60 == 0:
                    pit_watch.update(ir)
            distance_now = read(ir, "LFodometer")
            if distance_now is not None:
                if odometer is not None and distance_now < odometer - 50:
                    new_set = True               # applied below, once the pit read of the old set is used
                elif odometer is None and distance_now < 100:
                    new_set = True
                odometer = distance_now
            if on_track and run.session.startswith("Race") and not grid_said \
                    and (read(ir, "SessionState", 0) or 0) in (2, 3):
                grid_said = True
                to_say.append((time.perf_counter() + 2.0, "Lap one. Practice brakes. Leave room"))
            if hasattr(voice, "prepare_later"):       # rev 5.3: likely lines are made in the garage
                voice.idle = not on_track
                key = (id(run.reference), tuple(sorted(apexes.limits)) if apexes is not None else ())
                if run.reference is not None and key != voice_ready_for:
                    voice_ready_for = key
                    voice.prepare_later(likely_lines(run.reference, apexes))
            if on_track:
                if not was_on_track:
                    ready = "Agent ready" if timer else "Agent ready, no reference lap"
                    if timer and settings["reference"] == "session":
                        ready += ". Reference: session best"
                    elif timer and settings["reference"] == "ideal":
                        ready += ". Reference: best of each corner"
                    elif timer and settings["reference"] == "pro":
                        ready += ". Reference: pro lap"
                    to_say.append((time.perf_counter() + 1.5, ready))

                if lap is not None and last_lap is not None and lap > last_lap:
                    pending = (last_lap, time.perf_counter(), prev_lap_time)
                    lap_card = None
                    if lap_rows and stint_laps >= 1 and not on_pit_road and run.reference is not None:
                        mode = mode_name()
                        against = {"file": ("your lap on file", run.reference),
                                   "ideal": ("your best corners", ideal_reference),
                                   "pro": ("the pro lap", pro_reference)}.get(mode)
                        if against is not None and against[1]:
                            against = (against[0], against[1]["lap_time"])
                        elif recorder is not None and recorder.best is not None:
                            against = ("your session best", recorder.best[0])
                        lap_card = dict(lap=last_lap, corners=list(lap_rows), against=against)
                    lap_rows = []
                if pending is not None:
                    finished_lap, crossed_at, time_before = pending
                    if lap_time > 0 and lap_time != time_before:
                        run.laps.append((run.session, finished_lap, lap_time))
                        stint.lap(lap_time, (run.session, finished_lap) not in run.not_clean)
                        if stint_laps >= 2:
                            fuel.lap_times = (fuel.lap_times + [lap_time])[-6:]
                        print(f"Lap {finished_lap}: {display_lap_time(lap_time)}")
                        EVENTS.emit("lap", lap=finished_lap, time=lap_time, session=run.session,
                                    incidents=read(ir, "PlayerCarMyIncidentCount"),
                                    clean=(run.session, finished_lap) not in run.not_clean)
                        if lap_card is not None and lap_card["lap"] == finished_lap and overlay is not None \
                                and settings.get("lap_card", True) and not race_over \
                                and not (run.session.startswith("Race")
                                         and (settings["level"] < 2 or finished_lap <= max(quiet_through, RACE_QUIET_LAPS))):
                            overlay.card("lap", lap_card_data(lap_card, lap_time, (run.session, finished_lap)
                                                              in run.not_clean), hold_s=LAP_CARD_S)
                        lap_card = None
                        if settings["lap_time"] and stint_laps >= 1:
                            to_say.add(spoken_lap_time(lap_time), "lap")
                        pending = None
                    elif time.perf_counter() - crossed_at > LAPTIME_WAIT_S:
                        print(f"Lap {finished_lap}: no time posted (out lap or invalid lap)")
                        pending = None

                crossed_line = lap is not None and last_lap is not None and lap > last_lap
                if crossed_line and run.session.startswith("Race"):
                    if last_lap <= 0:
                        fuel.start_line(read(ir, "FuelLevel"))
                    fuel.crossing(read(ir, "SessionTime", 0.0), on_pit_road)
                if crossed_line:
                    tyres.line()
                    if wearm is not None and not on_pit_road:
                        wearm.line(clean=not wear_dirty)
                    wear_dirty = False
                if on_pit_road:
                    stint_laps = 0
                    lap_losses = []
                    fuel.restart()
                elif crossed_line:
                    stint_laps += 1
                    drop_wrap = stint_laps == 1
                    fuel.line(read(ir, "FuelLevel"), None, green=stint_laps >= 2)
                # pit road: the stint summary on the overlay until you leave the pit lane
                if run.session.startswith("Race") and was_on_track:
                    if on_pit_road and not was_on_pit_road:
                        fuel.pit_in()
                    elif was_on_pit_road and not on_pit_road and last_lap is not None and last_lap >= 1:
                        fuel.pit_out()
                        strategy.pitted()
                if on_pit_road and not was_on_pit_road:
                    pit_entry_wear, pit_card_measured = live_wear_left(), False
                    if stint.laps and overlay is not None:
                        overlay.card("pit", pit_card("PIT  STINT"))
                elif on_pit_road and not pit_card_measured and overlay is not None and stint.laps \
                        and ticks % 30 == 0 and measured_wear():
                    pit_card_measured = True                 # the stall read arrived: show it
                    overlay.card("pit", pit_card("PIT  STINT"))
                if was_on_pit_road and not on_pit_road:
                    if overlay is not None:
                        overlay.clear_card("pit")
                    stint.start(read(ir, "PlayerCarMyIncidentCount"))
                # pit road: say how much fuel to add on the way in; on the way out, check for a new set
                if on_pit_road and not was_on_pit_road:
                    found, kind = fuel_status()
                    if kind == "Race" and found is not None and found[0] == "short":
                        amount = re.search(r"[Aa]dd ([\d.]+ \w+)", found[1])
                        text = f"Pit. Add {amount.group(1)}" if amount else "Pit. Fill up"
                        menu = pit_menu_wrong()
                        if menu is not None:
                            text += f". Pit menu is set to {words(menu)}"
                        if fuel.more:
                            text += ". One lap more is included"
                        run.notes.append(f"Fuel at pit entry, lap {lap}: {found[1]}"
                                         + (f" (pit menu set to {menu:.1f} L)" if menu is not None else ""))
                        to_say.append((0.0, text))
                if on_pit_road:
                    # wear only updates in the stall; keep the most worn read (the set you came in on)
                    wear = [read(ir, f"{w}wear{s}") for w in ("LF", "RF", "LR", "RR") for s in "LMR"]
                    if all(v is not None for v in wear):
                        values = [round(sum(wear[i:i + 3]) / 3 * 100, 1) for i in range(0, 12, 3)]
                        if stall_wear is None or sum(values) < sum(stall_wear):
                            stall_wear = values
                if was_on_pit_road and not on_pit_road:
                    if stall_wear is not None and min(stall_wear) < 99.5:   # nothing to log for a fresh set
                        tyres.log_wear(lap, stall_wear)
                    if wearm is not None:
                        try:
                            corners4 = ("LF", "RF", "LR", "RR")
                            if stall_wear is not None and min(stall_wear) < 99.5:
                                pred = wearm.left()
                                read_left = dict(zip(corners4, stall_wear))
                                fresher = all(read_left[c] > pred[c] + 0.8 for c in corners4) and not new_set \
                                    and distance_now is None
                                run.notes.append("Tyre model check, lap " + str(lap) + ": " + "  ".join(
                                    f"{c} model {pred[c]:.1f} / read {read_left[c]:.1f}" for c in corners4)
                                    + ("  (read above the model on every tyre: reset or new tyres, "
                                       "model restarted from the read)" if fresher else ""))
                                if fresher:
                                    raise StopIteration          # skip the calibration below, anchor next
                                # the read corrects this track's wear per lap straight away (rev 6.0: on
                                # known tracks too, less); the .ibt refit replaces it after the session
                                ratios = wearm.learn(read_left)
                                if ratios is not None:
                                    (here / "cars" / f"{car_key}_tyre_model.json").write_text(
                                        json.dumps(wear_model, indent=1), encoding="utf-8")
                                    run.notes.append("Tyre model: wear corrected from this read, read/model "
                                                     + "  ".join(f"{c} x{v:.2f}" for c, v in ratios.items()))
                            now_left = live_wear_left()
                            if now_left:
                                wearm.anchor(now_left)         # count from what iRacing reports now
                        except StopIteration:
                            now_left = live_wear_left()
                            if now_left:
                                wearm.anchor(now_left)
                        except Exception as exc:
                            run.notes.append(f"Tyre model check failed: {exc}")
                    stall_wear = None
                    if distance_now is None:             # no tyre distance: a stop counts as a new set
                        tyres.new_set()
                if new_set and not on_pit_road and speed > 5:       # moving: the read of the old set is used by now
                    new_set = False
                    tyres.new_set()
                    if wearm is not None:
                        wearm.new_set()
                    print("    tyres: new set, wear counts from 100 percent")
                was_on_pit_road = on_pit_road
                out_lap = stint_laps < 1                     # no feedback until the line is crossed

                # off the racing surface, or a new incident point: that piece of track is not timed
                incidents = read(ir, "PlayerCarMyIncidentCount")
                trouble = None
                wheels_off = False
                if read(ir, "PlayerTrackSurface", 3) == 0:
                    off_since = off_since or time.perf_counter()
                    if short_off is None:
                        short_off = (time.perf_counter(), read(ir, "LapDistPct", 0.0), lap)
                    if time.perf_counter() - off_since >= OFF_TRACK_S:
                        trouble = "off track"
                    wheels_off = time.perf_counter() - off_since >= SHORT_OFF_S and not on_pit_road
                else:
                    off_since = None
                    # back on the track: an off of 0.3 s or more is a track-limits off, incident or not
                    if short_off is not None and time.perf_counter() - short_off[0] >= SHORT_OFF_S \
                            and timer is not None and not on_pit_road and short_off[2] is not None:
                        where, part = timer.corner_at(short_off[1])
                        if where:
                            limit_laps.setdefault(where, []).append((short_off[2], part))
                            stint.off(where, part)
                            if part == "exit":
                                report.off(short_off[2], where)
                            EVENTS.emit("track_limits", lap=short_off[2], corner=where, part=part,
                                        seconds=time.perf_counter() - short_off[0])
                            print(f"    track limits: {where} {part}, "
                                  f"{time.perf_counter() - short_off[0]:.1f} s off")
                    short_off = None
                if incidents is not None and last_incidents is not None and incidents > last_incidents:
                    gained = incidents - last_incidents
                    trouble = {1: "off track", 2: "loss of control", 4: "contact"}.get(gained, "incident")
                    print(f"    incident +{gained} ({trouble})")
                    EVENTS.emit("incident", lap=lap, points=gained, what=trouble,
                                pct=read(ir, "LapDistPct"), speed=speed)
                    explain_at = (time.perf_counter() + INCIDENT_EXPLAIN_S, lap, gained)
                    if run.session.startswith("Race") and gained >= 2 and lap is not None \
                            and lap <= RESET_LAPS and not race_over:
                        quiet_through = max(quiet_through, lap + 3)
                        if not reset_said:
                            reset_said = True
                            run.notes.append(f"Reset call, lap {lap}: quiet to lap {quiet_through}")
                            to_say.append((time.perf_counter() + 2.5,
                                           "Reset. Three laps of rhythm. No moves under braking"))
                last_incidents = incidents
                stint.incidents = incidents
                if stint.incidents0 is None:
                    stint.incidents0 = incidents
                # rev 5.3: a lap with wheels off for 0.3 s or an incident is not a clean lap. It can't be
                # the session best or the reference (the corner times are still logged as before)
                if (wheels_off or trouble) and lap is not None:
                    if trouble and trouble != "off track":
                        run.not_clean[(run.session, lap)] = trouble
                    else:
                        run.not_clean.setdefault((run.session, lap), "wheels off")
                    if live_ref is not None:
                        live_ref.spoil()
                    if recorder is not None:
                        recorder.spoil()
                # apex limits: every pass on a dry track, except the out lap
                if car_key_seen is not None and run.reference is not None and not track_wet:
                    if apexes is None:
                        apex_path = here / "cars" / f"{car_key_seen}_{track_key}_apex.json"
                        fresh = not apex_path.exists()
                        apexes = ApexCoach(apex_path)
                        if apexes.limits:
                            print("Apex limits: " + ", ".join(f"{k} {v[1]:.0f}" for k, v in apexes.limits.items()))
                        if fresh and not REPLAY:             # first time here: learn from the files on the PC
                            threading.Thread(target=seed_apexes, daemon=True,
                                             args=(car_key_seen, track_key, run.reference, apex_seeds)).start()
                    if apex_seeds:
                        count = apexes.seed(apex_seeds.pop())
                        line = (f"Apex limits learned from {count} passes in your telemetry files: "
                                + (", ".join(f"{k} {v[1]:.0f}" for k, v in apexes.limits.items()) or "none yet"))
                        print(line)
                        run.notes.append(line)
                    if apex_ref is not run.reference:
                        apex_ref, apex_watch = run.reference, ApexWatch(run.reference)
                    if on_pit_road or out_lap or damp_active or race_over:
                        apex_watch.reset()
                    else:
                        passed = apex_watch.update(read(ir, "SessionTime", 0.0), read(ir, "LapDistPct", 0.0),
                                                   speed * 3.6, read(ir, "PlayerTrackSurface", 3) == 0, lap,
                                                   0 if incidents is None or apex_inc is None
                                                   else incidents - apex_inc)
                        if passed is not None:
                            where, on_lap, apex, off, seconds = passed
                            outcome = apexes.add(where, apex, off, seconds)
                            report.passed(on_lap, where, apex, off)
                            EVENTS.emit("apex", lap=on_lap, corner=where, kph=apex, off=off, seconds=seconds,
                                        after_call=outcome)
                            if outcome == "good" and where not in apex_praised:
                                apex_praised.add(where)
                                apex_good.append(f"{where} good. {apex:.0f}")
                    apex_inc = incidents
                if live_ref is not None:
                    if on_pit_road:
                        live_ref.interrupt()
                    elif live_ref.update(read(ir, "SessionTime", 0.0), read(ir, "LapDistPct", 0.0), speed,
                                         read(ir, "Throttle", 0.0), read(ir, "Brake", 0.0), read(ir, "Gear", 0)):
                        if live_ref.built_time is None:
                            print(f"    reference: clean lap {live_ref.clean_laps} of {live_ref.laps_needed}, "
                                  f"best {display_lap_time(live_ref.best[0])}")
                        if (getattr(live_ref, "upgrade", False) and live_ref.best is not None
                                and live_ref.best[0] < live_ref.built_time - REF_UPGRADE_S):
                            try:
                                old_time = live_ref.built_time
                                archived = live_ref.archive_old()
                                live_ref.build()
                                built, _ = load_reference(here / "references", car_key, live_ref.track_key)
                                run.reference = built
                                timer_file = CornerTimer(built, advance_s=float(settings.get("cue_advance_s", 0.0)),
                                                         track_length_m=live_length)
                                apply_level(timer_file, settings["level"])
                                apply_reference()
                                if ideal_reference is not None and built["lap_time"] <= ideal_reference["lap_time"]:
                                    timer_ideal, ideal_reference = None, None   # stale: slower than one lap
                                    if settings["reference"] == "ideal":
                                        settings["reference"] = "best"
                                        apply_reference()
                                run.notes.append(f"Reference file moved to your new best lap: {display_lap_time(old_time)} -> "
                                                 f"{display_lap_time(built['lap_time'])} (lap {lap - 1})"
                                                 + (f" (old file archived as {archived.name})" if archived else ""))
                                print(f"    reference: new best {display_lap_time(built['lap_time'])}, file updated")
                                to_say.append((time.perf_counter() + 2.5,
                                               "Reference updated"))
                            except Exception as exc:
                                live_ref.upgrade = False
                                run.notes.append(f"Reference update failed: {exc}")
                        build_now = live_ref.ready()
                        if build_now:
                            try:
                                built = live_ref.build()
                            except Exception as exc:          # keep coaching without a reference
                                print(f"    reference build failed: {exc}")
                                run.notes.append(f"Reference build failed: {exc}")
                                live_ref.laps_needed = 10 ** 6
                                build_now = False
                        if build_now:
                            built, _ = load_reference(here / "references", car_key, live_ref.track_key)
                            old_tyres = tyres
                            timer, recorder, tyres = use_reference(built, live_length)
                            timer_file = timer
                            tyres.age, tyres.wear_log = old_tyres.age, old_tyres.wear_log
                            apply_reference()
                            corners = sum(1 for seg in built["segments"] if seg.get("kind") != "straight")
                            text = (f"Reference built from your best lap, "
                                    f"{spoken_reference_time(built['lap_time'])}. {corners} corners. "
                                    f"Coaching starts next lap")
                            run.notes.append(f"Reference built live: {display_lap_time(built['lap_time'])}, "
                                             f"{corners} corners, saved to {live_ref.path.name}")
                            to_say.append((0.0, text))
                if not on_pit_road:
                    blackbox.update(read(ir, "SessionTime", 0.0), read(ir, "LapDistPct", 0.0), speed,
                                    read(ir, "Brake", 0.0), read(ir, "Throttle", 0.0),
                                    read(ir, "SteeringWheelAngle", 0.0), read(ir, "YawRate", 0.0),
                                    read(ir, "Gear", 0), read(ir, "PlayerTrackSurface", 3), incidents, out_lap)
                if explain_at is not None and time.perf_counter() >= explain_at[0]:
                    found = blackbox.explain(run.reference if timer is not None else None)
                    line = found[2] if found else "nothing found"
                    print(f"    [incident explained] {line}")
                    run.notes.append(f"Incident +{explain_at[2]}x, lap {explain_at[1]}: {line}")
                    explain_at = None
                tyres.tick(read(ir, "LapDistPct", 0.0), speed * 3.6, read(ir, "YawRate", 0.0),
                           read(ir, "SteeringWheelAngle", 0.0), on_pit_road)
                if wearm is not None and not on_pit_road:
                    wearm.tick(speed, read(ir, "LatAccel", 0.0), read(ir, "LongAccel", 0.0), read(ir, "Brake", 0.0),
                               read(ir, "dcBrakeBias", 50.0),
                               {c: read(ir, f"{c}shockDefl") for c in ("LF", "RF", "LR", "RR")})
                if trouble:
                    wear_dirty = True
                    tyres.spoil()
                    if live_ref is not None:
                        live_ref.spoil()
                    if timer is not None:
                        timer.spoil(trouble)
                    if recorder is not None:
                        recorder.spoil()
                    monitor.interrupt()

                if timer is not None:
                    if on_pit_road:
                        timer.reset()
                        if recorder is not None:
                            recorder.interrupt()
                    else:
                        lap_pct, lap_clock = read(ir, "LapDistPct", 0.0), read(ir, "SessionTime", 0.0)
                        if recorder is not None and lap is not None and lap <= 1 and run.session.startswith("Race"):
                            recorder.spoil()               # the standing or rolling start lap
                        if recorder is not None and recorder.update(lap_pct, lap_clock, speed * 3.6,
                                                                    read(ir, "Throttle", 0.0),
                                                                    read(ir, "Brake", 0.0)):
                            print(f"Session best: {display_lap_time(recorder.best[0])}")
                            first_damp = damp_active and mode_name() == "damp" and \
                                (not run.ref_modes or run.ref_modes[-1] != "damp")
                            if effective_mode() == "session":
                                apply_reference()
                            if first_damp:
                                run.ref_modes.append("damp")
                                lap_losses = []
                                to_say.append((0.0, "Damp track. Coaching against your best lap today"))
                            # the lap after a best lap is the one that gets over-driven
                            if session_bests and LEVELS[settings["level"]][3] and not run.session.startswith("Race"):
                                beat_file = recorder.best[0] < run.reference["lap_time"]
                                to_say.append((0.0, ("Personal best" if beat_file else "Session best")
                                               + ". Next lap at 95 percent"))
                            session_bests += 1
                        results, cue = timer.update(lap_pct, lap_clock, speed,
                                                    read(ir, "Throttle", 0.0), read(ir, "Brake", 0.0),
                                                    read(ir, "SteeringWheelAngle", 0.0), read(ir, "YawRate", 0.0))
                        if not timer.active or out_lap or race_over:
                            results, cue = [], None
                        race_quiet = run.session.startswith("Race") and lap is not None \
                            and lap <= max(quiet_through, RACE_QUIET_LAPS)
                        if race_quiet:
                            cue = None                       # laps 1-3 of a race: logged, not spoken
                        if drop_wrap and results:
                            # a straight that crosses the line was started on the out lap: not timed
                            if results[0][0] in timer.wrap_names:
                                results = results[1:]
                            drop_wrap = False
                        for name, seconds, delta, entry, exit_, spoiled, cause, measured in results:
                            if spoiled:
                                corner_off = name[6:] if name.startswith("After ") else name
                                off_counts[corner_off] = off_counts.get(corner_off, 0) + 1
                                run.add_off(lap, name, seconds, spoiled)
                                if not name.startswith("After "):
                                    lap_rows.append((name, None, None))
                                print(f"    {name:<22}{seconds:>8.3f}  not timed: {spoiled}")
                                continue
                            run.add_corner(lap, name, seconds, delta, entry, exit_, cause, measured)
                            report.add(lap, name, seconds, delta, measured)
                            if not name.startswith("After "):          # corners only, not straights
                                lap_losses.append((delta, name, (measured or {}).get("_short")))
                                stint.corner(name, delta, (measured or {}).get("_short"))
                                lap_rows.append((name, delta, (measured or {}).get("_short")))
                            split = "" if entry is None else f"   entry {entry:+.3f}  exit {exit_:+.3f}"
                            print(f"    {name:<22}{seconds:>8.3f}  {delta:+.3f}{split}"
                                  f"{'   ' + cause if cause else ''}")
                        # an exit run wide on the throttle at a corner you have already gone off at
                        for name, wide in timer.wide_events:
                            wide_counts[name] = wide_counts.get(name, 0) + 1
                            if wide >= WIDE_RISK and off_counts.get(name, 0) >= 1 \
                                    and lap - wide_calls.get(name, -99) >= WIDE_CALL_LAPS and not out_lap \
                                    and not race_over and not race_quiet:
                                wide_calls[name] = lap
                                text = f"{name}, running wide on the throttle. Less entry speed"
                                run.add_cue(lap, text)
                                run.notes.append(f"Risk, lap {lap}: {name} exit with {wide * 100:.0f}% more lock than "
                                                 f"usual on the throttle (gone off there "
                                                 f"{'once' if off_counts[name] == 1 else str(off_counts[name]) + ' times'})")
                                to_say.append((0.0, text))
                        timer.wide_events = []
                        if cue is not None and LEVELS[settings["level"]][0]:
                            last_cue = spoken_delta(*cue)
                            run.add_cue(lap, last_cue)
                            to_say.append((0.0, last_cue))
                        # end of the lap: one focus, the corner that lost the most on this lap
                        if crossed_line:
                            start_lap = run.session.startswith("Race") and lap is not None \
                                and lap <= max(quiet_through, RACE_QUIET_LAPS)
                            if lap_losses and LEVELS[settings["level"]][3] and not start_lap and not race_over:
                                delta, name, short = max(lap_losses)
                                if delta < FOCUS_MIN_S:
                                    text = "No focus. Every corner within a tenth"
                                elif short:
                                    text = f"Focus {name}. {short[0].upper() + short[1:]}, plus {delta:.1f}"
                                else:
                                    text = f"Focus {name}, plus {delta:.1f}"
                                last_cue = text
                                run.add_cue(lap, text)
                                to_say.append((0.0, text))
                            # exit throttle that changes from lap to lap (one call every few laps)
                            if LEVELS[settings["level"]][3] and not race_over and not start_lap:
                                found_var = timer.throttle_variance()
                                if found_var is not None:
                                    spread, var_name = found_var
                                    corner_ok = lap - var_calls.get(var_name, -99) >= VAR_CORNER_LAPS
                                    if spread >= VAR_STD and corner_ok and lap - var_last >= VAR_CALL_LAPS:
                                        var_last, var_calls[var_name] = lap, lap
                                        text = f"{var_name} exit, throttle inconsistent"
                                        run.add_cue(lap, text)
                                        run.notes.append(f"Throttle consistency, lap {lap}: {var_name} exit, "
                                                         f"spread {spread * 100:.0f}% of pedal over the last laps")
                                        to_say.append((0.0, text))
                            lap_losses = []

                # traction control changes are noted (cars that have it)
                if crossed_line and CAR.get("tc"):
                    tc_now = read(ir, "dcTractionControl")
                    if tc_now is not None and tc_seen is not None and tc_now != tc_seen:
                        run.notes.append(f"TC {tc_seen:g} -> {tc_now:g}, lap {lap}")
                    if tc_now is not None:
                        tc_seen = tc_now

                # damp track (not declared wet): compare with this session's best, with causes
                if crossed_line and timer is not None and not track_wet:
                    wetness = read(ir, "TrackWetness", 0) or 0
                    declared = bool(read(ir, "WeatherDeclaredWet", False))
                    if not damp_active and not damp_manual and not declared and wetness >= DAMP_WETNESS:
                        damp_active, dry_lines = True, 0
                        run.notes.append(f"Damp track (wetness {wetness}), lap {lap}: coaching against the "
                                         f"session best")
                        if recorder is not None and recorder.best is not None:
                            apply_reference()
                            run.ref_modes.append("damp")
                            lap_losses = []
                            to_say.append((0.0, "Damp track. Coaching against your best lap today"))
                        else:
                            to_say.append((0.0, "Damp track. Coaching against your best lap today, "
                                                "after your first clean lap"))
                    elif damp_active:
                        dry_lines = dry_lines + 1 if 0 < wetness < DAMP_WETNESS else 0
                        if dry_lines >= DRY_LINES or declared:
                            damp_active = False
                            apply_reference()
                            run.ref_modes.append(mode_name())
                            lap_losses = []
                            run.notes.append(f"Track dry, lap {lap}: back to your reference choice")
                            if not declared:
                                to_say.append((0.0, "Track dry. Back to your reference"))

                # end of the lap: one corner off the track on most recent laps
                if crossed_line and not on_pit_road and stint_laps >= 1 and LEVELS[settings["level"]][3] \
                        and lap is not None and not race_over:
                    done = lap - 1
                    for where, events in limit_laps.items():
                        recent = [(l, part) for l, part in events if done - LIMIT_LAPS < l <= done]
                        laps_off = len({l for l, _ in recent})
                        if laps_off >= LIMIT_COUNT and done - limit_calls.get(where, -99) >= LIMIT_CALL_LAPS:
                            limit_calls[where] = done
                            part = max(("entry", "exit"), key=lambda x: sum(1 for _, q in recent if q == x))
                            text = (f"{where} {part}: off the track {laps_off} of the last {LIMIT_LAPS} laps. "
                                    + ("Leave room on the exit" if part == "exit" else "Brake a little earlier"))
                            run.notes.append(f"Track limits, lap {done}: {where} {part}, off on {laps_off} "
                                             f"of the last {LIMIT_LAPS} laps")
                            if where not in warn_armed:      # else the warning before it says it
                                run.add_cue(lap, text)
                                to_say.append((0.0, text))
                            break                            # one at a time

                if crossed_line and apex_good and LEVELS[settings["level"]][3] and not race_over:
                    text = apex_good.pop(0)                  # it worked: said once per corner, at the line
                    apex_good.clear()
                    run.add_cue(lap, text)
                    to_say.add(text, "coach")

                # problem corners: off the track on 2 of the last 5 laps -> warn on the straight before
                if crossed_line and lap is not None:
                    done = lap - 1
                    warn_armed = {}
                    for where, events in limit_laps.items():
                        recent = [(l, part) for l, part in events if done - LIMIT_LAPS < l <= done]
                        if len({l for l, _ in recent}) >= WARN_COUNT:
                            warn_armed[where] = max(("exit", "entry"),
                                                    key=lambda x: sum(1 for _, q in recent if q == x))
                    if run.reference is not None and not warn_at:
                        warn_at.update(warn_points(run.reference))
                pct_now = read(ir, "LapDistPct", 0.0)
                apex_on = apexes is not None and bool(apexes.limits) and cue_on("apex_calls")
                if (lock_warn or apex_on) and run.reference is not None and not warn_at:
                    warn_at.update(warn_points(run.reference))
                if lock_warn and not on_pit_road and not out_lap and not race_over and lap is not None \
                        and 1 <= stint_laps <= LOCK_WARN_STINT_LAPS and LEVELS[settings["level"]][3] \
                        and not (run.session.startswith("Race") and lap <= max(quiet_through, RACE_QUIET_LAPS)):
                    for where, wheel in lock_warn.items():
                        point = warn_at.get(where)
                        if point is not None and lock_warn_lap.get(where) != lap \
                                and crossed(prev_pct, pct_now, point):
                            lock_warn_lap[where] = lap
                            lock_warn_said[where] = lock_warn_said.get(where, 0) + 1
                            text = (f"{where}. Rear locks, ease off as you turn in" if "rear" in wheel
                                    else f"{where}. Lighter first hit, {wheel} locks")
                            run.add_cue(lap, text)
                            to_say.append((0.0, text))
                # rev 5.3: the apex speed to aim for, on the straight before (first flying lap of a run,
                # then only after a pass that was too fast or off)
                if apex_on and not on_pit_road and not out_lap and not race_over and not track_wet \
                        and not damp_active and lap is not None and LEVELS[settings["level"]][3] \
                        and not (run.session.startswith("Race") and lap <= max(quiet_through, RACE_QUIET_LAPS)):
                    due = [w for w in apexes.limits if warn_at.get(w) is not None and apex_said.get(w) != lap
                           and crossed(prev_pct, pct_now, warn_at[w]) and apexes.wants_call(w, stint_laps == 1)]
                    if due:
                        where = max(due, key=apexes.off_share)      # one corner per straight
                        apex_said[where] = lap
                        text = apexes.text(where)
                        apexes.called(where, lap)
                        run.add_cue(lap, text)
                        EVENTS.emit("apex_call", lap=lap, corner=where, target=apexes.limits[where][1],
                                    limit=apexes.limits[where][0])
                        to_say.add(text, "warning")
                if warn_armed and not on_pit_road and not out_lap and not race_over and lap is not None \
                        and LEVELS[settings["level"]][3]:
                    for where, part in warn_armed.items():
                        if part == "exit" and apex_on and where in apexes.limits:
                            continue                        # the apex speed is the better advice there
                        point = warn_at.get(where)
                        if point is not None and warn_said.get(where) != lap and crossed(prev_pct, pct_now, point):
                            warn_said[where] = lap
                            text = (f"{where} exit. Wait for the wheel" if part == "exit"
                                    else f"{where}. Brake a touch earlier")
                            run.add_cue(lap, text)
                            run.warnings = getattr(run, "warnings", 0) + 1
                            to_say.append((0.0, text))
                # car ahead into a braking zone (sprint 2): said at once, ahead of any cue
                if cue_on("traffic_warnings") and not on_pit_road and lap is not None \
                        and not race_over and speed > 17 and run.reference is not None and live_length:
                    found = traffic.update(ir, pct_now, live_length, t0)
                    if not brake_points:
                        brake_points[:] = [(seg["start_pct"], seg["name"]) for seg in run.reference.get("segments", [])
                                           if seg.get("kind") == "corner"]
                    if found is not None and brake_points:
                        gap, closing_ms = found          # not "closing": that is the window-closed event
                        to_brake, corner = min((((bp - pct_now) % 1.0) * live_length / speed, name)
                                               for bp, name in brake_points)
                        tight = gap / speed <= TRAFFIC_GAP_S or (gap <= TRAFFIC_NEAR_M
                                                                 and closing_ms >= TRAFFIC_CLOSING_MS)
                        if tight and TRAFFIC_LOOK_S[0] <= to_brake <= TRAFFIC_LOOK_S[1] \
                                and t0 - traffic_said_at >= TRAFFIC_MIN_GAP_S and lap not in traffic_said_lap.values() \
                                and traffic_said_lap.get(corner) != lap - 1:
                            traffic_said_at, traffic_said_lap[corner] = t0, lap
                            spoken = settings["level"] in TRAFFIC_LEVELS     # rev 5.2: level 2 only
                            if spoken:
                                run.traffic_calls = getattr(run, "traffic_calls", 0) + 1
                            else:
                                run.traffic_silent = getattr(run, "traffic_silent", 0) + 1
                            run.notes.append(f"Car ahead, lap {lap}: {gap:.0f} m before {corner} "
                                             f"({gap / speed:.2f} s), closing {closing_ms:+.1f} m/s"
                                             + ("" if spoken else f" (not said: level {settings['level']})"))
                            EVENTS.emit("car_ahead", lap=lap, corner=corner, gap_m=gap, gap_s=gap / speed,
                                        closing=closing_ms, to_brake_s=to_brake, spoken=spoken,
                                        level=settings["level"])
                            if spoken:
                                run.add_cue(lap, TRAFFIC_TEXT)
                                speak(TRAFFIC_TEXT, control=True)
                else:
                    traffic.update(None, None, None, t0)
                # braking in a slide (sprint 2)
                slide = slides.update(t0, speed, read(ir, "SteeringWheelAngle", 0.0), read(ir, "YawRate", 0.0),
                                      read(ir, "Brake", 0.0))
                if slide is not None and not on_pit_road:
                    seconds, braked = slide
                    run.slides = getattr(run, "slides", 0) + 1
                    if braked < SLIDE_BRAKE:
                        EVENTS.emit("slide", lap=lap, seconds=seconds, brake=braked, pct=pct_now)
                    if braked >= SLIDE_BRAKE:
                        run.slide_brakes = getattr(run, "slide_brakes", 0) + 1
                        EVENTS.emit("slide", lap=lap, seconds=seconds, brake=braked, pct=pct_now)
                        where = timer.corner_at(pct_now)[0] if timer is not None else None
                        run.notes.append(f"Braked in a slide, lap {lap}: {where or 'unknown'}, "
                                         f"{seconds:.1f} s, brake up to {braked:.0%}")
                        if t0 - slide_said_at >= SLIDE_CALL_GAP_S and not race_over and cue_on("slide_calls"):
                            slide_said_at = t0
                            run.add_cue(lap, SLIDE_TEXT)
                            to_say.append((0.0, SLIDE_TEXT))
                prev_pct = pct_now

                # end of the lap: tyre and fuel calls (tyres at the lap-focus levels; fuel in races)
                start_quiet = run.session.startswith("Race") and lap is not None \
                    and lap <= max(quiet_through, RACE_QUIET_LAPS)
                racing = run.session.startswith("Race")
                if crossed_line and not on_pit_road and stint_laps >= 1 and racing:
                    # rev 6.0: one place decides what is said about fuel and tyres in a race, on every level
                    fuel_status()                    # refreshes the laps to go
                    if lap is not None and lap > RACE_QUIET_LAPS and not race_over:
                        plan = race_plan_now(lap)
                        advice = tyre_advice(tyres, wearm, track_wet, fuel.last_to_go)
                        if plan is not None:
                            EVENTS.emit("fuel_plan", lap=lap, litres=read(ir, "FuelLevel"), rate=fuel.rate(), **plan)
                        for text, kind in strategy.at_line(lap, plan, advice, words, pit_menu_wrong()):
                            print(f"    [strategy] {text}")
                            run.notes.append(f"Strategy, lap {lap}: {text}")
                            run.add_cue(lap, text)
                            to_say.add(text, kind)
                elif crossed_line and not on_pit_road and stint_laps >= 1:
                    if LEVELS[settings["level"]][3] and not start_quiet:
                        called = tyres.call()
                        if called is not None:
                            state, text, panel, line = called
                            print(f"    [tyres] {line}")
                            run.notes.append(f"Tyres, lap {lap}: {text}  ({line})")
                            to_say.append((0.0, text))
                            wear_call_lap = lap
                        elif wearm is not None and not track_wet and lap - wear_call_lap >= TYRE_CALL_LAPS:
                            worst = wearm.ratio()
                            if worst is not None and worst[1] >= WEAR_HARD_RATIO:
                                wear_call_lap = lap
                                name = tyre_model.NAMES[worst[0]]
                                text = (f"Tyres: working the {name} {(worst[1] - 1) * 100:.0f} percent "
                                        f"harder than your early laps")
                                print(f"    [tyres] {text}")
                                run.notes.append(f"Tyres, lap {lap}: {text}")
                                to_say.append((0.0, text))

                monitor.wet = bool(read(ir, "WeatherDeclaredWet", False))
                tyres.wet = track_wet
                # the track was declared wet (or dry again): switch reference after 10 s of the new state
                if session_ready and monitor.wet != track_wet:
                    if wet_since is None:
                        wet_since = time.perf_counter()
                    elif time.perf_counter() - wet_since >= 10.0 and crossed_line:
                        wet_since = None
                        session_ready, next_session_try = False, 0.0
                        lap_losses = []
                        run.notes.append(f"Lap {lap}: track declared {'wet' if monitor.wet else 'dry'}, "
                                         f"reference switched")
                        to_say.append((0.0, "Track wet. Wet reference" if monitor.wet
                                       else "Track dry. Dry reference"))
                else:
                    wet_since = None
                if on_pit_road or out_lap:             # pit road and the out lap: tyres are cold
                    monitor.interrupt()
                    monitor.bias = read(ir, "dcBrakeBias", monitor.bias)
                    monitor.zones = monitor.by_bias.setdefault(round(monitor.bias, 2), []) \
                        if monitor.bias is not None else monitor.zones
                else:
                    lf = read(ir, "LFspeed")
                    wheels = None
                    if lf is not None and speed > 8:
                        wheels = (lf, read(ir, "RFspeed", speed), read(ir, "LRspeed", speed),
                                  read(ir, "RRspeed", speed))
                    had = monitor.has_wheels
                    monitor.update(read(ir, "SessionTime", 0.0), speed, read(ir, "Brake", 0.0),
                                   read(ir, "YawRate", 0.0), read(ir, "LatAccel", 0.0),
                                   read(ir, "SteeringWheelAngle", 0.0),
                                   bool(read(ir, "BrakeABSactive", False)),
                                   read(ir, "dcBrakeBias"), wheels,
                                   read(ir, "LongAccel"), read(ir, "LapDistPct"))
                    if had is None and monitor.has_wheels is not None:
                        line = "Wheel speeds in live data: " + (
                            "yes, full brake bias check" if monitor.has_wheels
                            else "no, brake bias check uses stability and rotation only")
                        print(line)
                        run.notes.append(line)

                fps = read(ir, "FrameRate", 0.0)
                if fps > 0 and speed > MIN_SPEED_FOR_FPS:
                    run.add_fps(fps)
            else:
                if was_on_track and stint.laps and overlay is not None:
                    overlay.card("pit", pit_card("GARAGE  RUN"))
                    stint.start(read(ir, "PlayerCarMyIncidentCount"))
                pending = None
                monitor.interrupt()
                if timer is not None:
                    timer.reset()
                if recorder is not None:
                    recorder.interrupt()

            was_on_track = on_track
            last_lap = lap
            prev_lap_time = lap_time

            braking = connected and on_track and (read(ir, "Speed", 0.0) or 0.0) > 15 \
                and (read(ir, "Brake", 0.0) or 0.0) > SPEECH_BRAKE
            to_say.pump(time.perf_counter(), braking, last_lap)
            if warn_armed and hasattr(voice, "prepare") and ticks % 300 == 0:
                voice.prepare([f"{w} exit. Wait for the wheel" if p == "exit" else f"{w}. Brake a touch earlier"
                               for w, p in warn_armed.items()])
            voice.pump()
            ticks += 1
            if overlay is not None and ticks % 4 == 0:      # 15 times a second is plenty
                overlay.status(connected, on_track, voice.muted, settings["level"], voice.volume,
                               reference_text())
                if ticks % 60 == 0 or not racing_now(on_track):
                    overlay.strip(race_strip() if racing_now(on_track) else None)
                overlay.tick(voice.speaking())

            if time.perf_counter() - t0 < 0.002:   # safety: never spin the CPU
                time.sleep(0.005)

    except KeyboardInterrupt:
        pass
    finally:
        keys.stop()
        if overlay is not None:
            overlay.close()
        try:
            ir.shutdown()
        except Exception:
            pass
        HEARTBEAT[1] = False                 # the summary and the telemetry reads can take a while
        if not closing.is_set():
            voice.finish()
        wrap_up()
        cleaned.set()
