"""cli: from coach_rev4.6.py (rev 5.0 split)."""
from .base import *  # noqa: F401,F403
from . import app as _app
from . import replay as _replay
from .app import main


class _Tee:
    """Writes what the coach prints to the console and to a log file."""

    def __init__(self, stream, log):
        self.stream, self.log = stream, log

    def write(self, text):
        try:
            self.stream.write(text)
        except Exception:
            pass
        try:
            self.log.write(text)
            self.log.flush()
        except Exception:
            pass

    def flush(self):
        for f in (self.stream, self.log):
            try:
                f.flush()
            except Exception:
                pass

    def __getattr__(self, name):
        return getattr(self.stream, name)


def _watchdog(log):
    """If the main loop stops ticking for FREEZE_S, write every thread's stack to the log once."""
    import traceback
    reported = False
    while True:
        time.sleep(2.0)
        stale = time.time() - HEARTBEAT[0]
        if HEARTBEAT[1] and stale > FREEZE_S and not reported:
            reported = True
            log.write(f"\n=== The coach has not ticked for {stale:.0f} s. What each thread is doing: ===\n")
            for ident, frame in sys._current_frames().items():
                log.write(f"--- thread {ident}\n")
                log.write("".join(traceback.format_stack(frame)))
            log.flush()
            print(f"[coach] frozen for {stale:.0f} s; details written to {log.name}")
        if stale < 1.0:
            reported = False


_LOCK = None


def single_instance(here):
    """One live coach at a time: a second start says so and stops (rev 5.0)."""
    global _LOCK
    try:
        f = open(here / "coach.lock", "a+")
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        _LOCK = f
        return True
    except OSError:
        return False
    except Exception:
        return True                      # no lock available: run anyway


def run_logged():
    here = HERE
    replay = _replay.setup(sys.argv, here)
    if replay is not None:
        sys.argv, here = replay
        _app.HERE = here
    elif not any(a in sys.argv for a in ("--say", "--move-overlay")) and not single_instance(here):
        print("Another coach is already running (Stop it in the launcher first).")
        try:
            input("Press Enter to close this window.")
        except Exception:
            pass
        raise SystemExit(2)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    log = None
    try:
        (here / "logs").mkdir(exist_ok=True)
        log = open(here / "logs" / f"console_{stamp}.txt", "w", encoding="utf-8", buffering=1)
        sys.stdout = _Tee(sys.__stdout__, log)
        sys.stderr = _Tee(sys.__stderr__, log)
        import faulthandler
        faulthandler.enable(file=log, all_threads=True)       # Windows crash details
        threading.Thread(target=_watchdog, args=(log,), daemon=True).start()
    except Exception as exc:
        print(f"Console log not available: {exc}")
    try:
        main()
    except SystemExit:
        raise
    except BaseException:
        import traceback
        HEARTBEAT[1] = False
        print("\nThe coach stopped with an error:")
        traceback.print_exc()
        if log is not None:
            print(f"\nThis is saved in {log.name}. Send it to Claude.")
        try:
            input("Press Enter to close this window.")
        except Exception:
            pass
        raise SystemExit(1)
