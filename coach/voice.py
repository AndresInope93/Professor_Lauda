"""voice: from coach_rev4.6.py (rev 5.0 split)."""
from .base import *  # noqa: F401,F403


class SapiVoice:
    """Windows built-in speech (SAPI). Offline. Speaks without blocking."""
    name = "Windows voice"

    ASYNC = 1
    PURGE_BEFORE_SPEAK = 2

    def __init__(self, enabled=True, rate=2, volume=100):
        self._voice = None
        self._pythoncom = None
        self.muted = False
        self.queue = deque()     # cues waiting their turn: each one is spoken in full
        self.volume = volume
        if not enabled:
            return
        try:
            import pythoncom
            import win32com.client
        except ImportError:
            sys.exit("Speech needs pywin32. Run:  pip install pywin32\n"
                     "(or start with --no-voice to log without speech)")
        self._pythoncom = pythoncom
        self._voice = win32com.client.Dispatch("SAPI.SpVoice")
        self._voice.Rate = rate
        self._voice.Volume = volume

    def set_volume(self, volume):
        self.volume = max(10, min(100, volume))
        if self._voice is not None:
            self._voice.Volume = self.volume

    def say(self, text, control=False):
        """control=True is the answer to a keypad action: it is spoken even when
        muted and replaces anything still being said."""
        if self.muted and not control:
            print(f"  [muted] {text}")
            return
        print(f"  [voice] {text}")
        if self._voice is None:
            return
        if control:                      # a key press: say it now, drop what was waiting
            self.queue.clear()
            self._voice.Speak(text, self.ASYNC | self.PURGE_BEFORE_SPEAK)
        else:                            # a cue: after whatever is being said, never over it
            self.queue.append(text)
            self.pump()

    def pump(self):
        if self._pythoncom is not None:
            self._pythoncom.PumpWaitingMessages()
        if self.queue and not self.speaking():
            self._voice.Speak(self.queue.popleft(), self.ASYNC)

    def speaking(self):
        try:
            return self._voice is not None and self._voice.Status.RunningState == 2
        except Exception:
            return False

    def finish(self, timeout_ms=4000):
        if self._voice is not None:
            while self.queue:
                self._voice.WaitUntilDone(timeout_ms)
                self._voice.Speak(self.queue.popleft(), self.ASYNC)
            self._voice.WaitUntilDone(timeout_ms)


class _WinPlayer:
    """Plays a WAV file without blocking (winsound, part of Python on Windows)."""

    def __init__(self):
        import winsound
        self._ws = winsound

    def play(self, path):
        self._ws.PlaySound(str(path), self._ws.SND_FILENAME | self._ws.SND_ASYNC | self._ws.SND_NODEFAULT)

    def stop(self):
        try:
            self._ws.PlaySound(None, 0)
        except Exception:
            pass


def _load_piper(model_path, speed):
    """A Piper voice on 3 CPU threads (the sim keeps the rest), made a sentence at a time."""
    try:
        from piper_tts import PiperVoice, SynthesisConfig
    except ImportError:
        from piper import PiperVoice, SynthesisConfig
    voice = PiperVoice.load(str(model_path))
    try:
        import onnxruntime
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 3
        options.inter_op_num_threads = 1
        voice.session = onnxruntime.InferenceSession(str(model_path), sess_options=options,
                                                     providers=["CPUExecutionProvider"])
    except Exception:
        pass                                      # keep Piper's own session
    config = SynthesisConfig(length_scale=1.0 / max(0.5, min(2.0, speed)))

    def synth(text):
        for chunk in voice.synthesize(text, syn_config=config):
            yield chunk.audio_int16_array, chunk.sample_rate
    return synth


class PiperSpeech:
    """Offline neural voice (Piper). Clips are made on a background thread and kept in
    voices/cache, so a cue heard before plays at once. Same interface as SapiVoice: cues wait
    their turn and are spoken in full; a key press is said at once and clears the queue."""

    MAX_WAIT_S = 2.5          # a cue whose first sentence takes longer than this is dropped
    SLOW_S = 1.0              # first sentence slower than this on average: suggest a medium voice
    PAD_S = 0.12              # gap after each clip

    def __init__(self, model_path, volume=100, speed=1.0, cache_dir=None, player=None, synth=None):
        self.muted = False
        self.volume = volume
        self.queue = deque()                 # (text, time asked) waiting to be played, in order
        self.model_name = Path(model_path).stem if model_path else "test"
        self.name = f"Piper {self.model_name}"
        self.speed = speed
        self.cache_dir = Path(cache_dir or ".")
        (self.cache_dir / "play").mkdir(parents=True, exist_ok=True)
        self._mem = {}                       # text -> {"chunks": [int16 arrays], "rate", "done"}
        self._playing = None                 # (text, next chunk) while a cue is being played
        self._todo = deque()
        self._later = deque()                # likely lines, made only while the car is in the garage
        self._idle = False
        self.ahead = 0                       # clips made that way
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._until = 0.0
        self.made, self.make_s = 0, 0.0      # clips made this run and the time it took
        self.first_s = 0.0                   # time to the first sentence, summed
        self.dropped = 0
        self.slow_noted = False
        self._player = player or _WinPlayer()
        self._synth = synth or _load_piper(model_path, speed)
        for _ in self._make("Ready"):        # first run warms the model up
            pass
        threading.Thread(target=self._work, daemon=True).start()

    def _make(self, text):
        """Sentences of the text as they are made: (int16 array, rate)."""
        made = self._synth(text)
        if isinstance(made, tuple):          # a maker that returns the whole clip at once
            yield made
        else:
            yield from made

    def _key(self, text):
        return hashlib.sha1(f"{self.model_name}|{self.speed:.2f}|{text}".encode("utf-8")).hexdigest()[:16]

    def _work(self):
        import numpy
        while True:
            self._wake.wait()
            later = None
            with self._lock:
                if self._todo:
                    text = self._todo.popleft()
                elif self._idle and self._later:
                    text = later = self._later.popleft()
                else:
                    self._wake.clear()
                    continue
            if text in self._mem:
                continue
            if later is not None:                    # to the disk cache only: read when it is needed
                self._make_ahead(later)
                continue
            path = self.cache_dir / f"{self._key(text)}.npz"
            try:
                if path.exists():
                    data = numpy.load(path)
                    parts = [data[k] for k in sorted(data.files) if k.startswith("part")] or [data["audio"]]
                    self._mem[text] = {"chunks": parts, "rate": int(data["rate"]), "done": True}
                else:
                    entry = {"chunks": [], "rate": 22050, "done": False}
                    self._mem[text] = entry
                    t0 = time.perf_counter()
                    for audio, rate in self._make(text):
                        if not entry["chunks"]:
                            self.first_s += time.perf_counter() - t0
                        entry["rate"] = rate
                        entry["chunks"].append(audio)
                    entry["done"] = True
                    self.made += 1
                    self.make_s += time.perf_counter() - t0
                    if self.made >= 8 and not self.slow_noted and self.first_s / self.made > self.SLOW_S:
                        self.slow_noted = True
                        print(f"  [voice] slow: {self.first_s / self.made:.1f} s to the first sentence. "
                              f"A medium voice (alan or lessac) is about twice as fast")
                    try:
                        numpy.savez(path, rate=entry["rate"],
                                    **{f"part{i:02d}": c for i, c in enumerate(entry["chunks"])})
                    except Exception:
                        pass
            except Exception as exc:
                print(f"  [voice] could not make '{text}': {exc}")
                self._mem[text] = None

    def _make_ahead(self, text):
        import numpy
        path = self.cache_dir / f"{self._key(text)}.npz"
        if path.exists():
            return
        try:
            made = list(self._make(text))
            numpy.savez(path, rate=made[0][1], **{f"part{i:02d}": a for i, (a, _) in enumerate(made)})
            self.ahead += 1
        except Exception:
            pass

    @property
    def idle(self):
        return self._idle

    @idle.setter
    def idle(self, value):
        """True while the car is not on track: the likely lines may be made now."""
        if value and not self._idle and self._later:
            self._wake.set()
        self._idle = bool(value)

    def prepare_later(self, texts):
        """Lines that will probably be needed: made while the car is in the garage (rev 5.3)."""
        with self._lock:
            self._later = deque(t for t in texts if t not in self._mem)
        if self._idle:
            self._wake.set()

    def prepare(self, texts):
        """Make these clips in the background now, so they play at once later."""
        with self._lock:
            for text in texts:
                if text not in self._mem and text not in self._todo:
                    self._todo.append(text)
        self._wake.set()

    def _need(self, text, first=False):
        if text in self._mem:
            return
        with self._lock:
            if text in self._todo:
                self._todo.remove(text)
            (self._todo.appendleft if first else self._todo.append)(text)
        self._wake.set()

    def set_volume(self, volume):
        self.volume = max(10, min(100, volume))

    def say(self, text, control=False):
        if self.muted and not control:
            print(f"  [muted] {text}")
            return
        print(f"  [voice] {text}")
        if control:
            self.queue.clear()
            self._player.stop()
            self._until = 0.0
            self._playing = None
            self.queue.append((text, time.perf_counter()))
            self._need(text, first=True)
        else:
            self.queue.append((text, time.perf_counter()))
            self._need(text)
        self.pump()

    def _play(self, text, part=0):
        import numpy
        import wave
        found = self._mem.get(text)
        if not found or part >= len(found["chunks"]):
            return
        audio, rate = found["chunks"][part], found["rate"]
        path = self.cache_dir / "play" / f"{self._key(text)}_{part}_{self.volume}.wav"
        if not path.exists():
            scaled = (audio.astype(numpy.float32) * (self.volume / 100.0)).clip(-32768, 32767)
            with wave.open(str(path), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(rate)
                out.writeframes(scaled.astype(numpy.int16).tobytes())
        self._player.play(path)
        self._until = time.perf_counter() + len(audio) / float(rate) + self.PAD_S

    def pump(self):
        if self.speaking():
            return
        if self._playing is not None:                # the next sentence of the cue being played
            text, part = self._playing
            entry = self._mem.get(text)
            if entry and part < len(entry["chunks"]):
                self._playing = (text, part + 1)
                self._play(text, part)
                return
            if entry and not entry["done"]:
                return                               # still being made: wait for it
            self._playing = None
        while self.queue:
            text, asked = self.queue[0]
            entry = self._mem.get(text, False)
            if entry is None:                        # could not be made
                self.queue.popleft()
                continue
            if entry and entry["chunks"]:
                self.queue.popleft()
                self._playing = (text, 1)
                self._play(text, 0)
                return
            if time.perf_counter() - asked > self.MAX_WAIT_S:
                self.queue.popleft()                 # too late to be useful
                self.dropped += 1
                continue
            return

    def speaking(self):
        return time.perf_counter() < self._until

    def finish(self, timeout_ms=4000):
        end = time.perf_counter() + timeout_ms / 1000.0
        while (self.queue or self.speaking() or self._playing) and time.perf_counter() < end:
            self.pump()
            time.sleep(0.05)

    def report(self):
        ahead = f"; {self.ahead} more made ahead in the garage" if self.ahead else ""
        if not self.made:
            return f"Voice: {self.name}, every clip from the cache" + ahead
        line = (f"Voice: {self.name}, {self.made} new clips made: first sentence after "
                f"{self.first_s / self.made:.2f} s, whole clip {self.make_s / self.made:.2f} s on average" + ahead)
        if self.dropped:
            line += f"; {self.dropped} cues dropped as too late"
        if self.first_s / self.made > self.SLOW_S:
            line += ". Slow: a medium voice (alan or lessac) is about twice as fast"
        return line


def make_voice(enabled, rate, volume, settings, here):
    """Piper when a voice file is there (settings "voice" picks it), else the Windows voice."""
    if not enabled:
        return SapiVoice(False, rate, volume)
    choice = settings.get("voice") or {}
    if choice.get("engine", "piper") == "piper":
        folder = here / VOICE_DIR
        model = choice.get("model")
        path = folder / f"{model}.onnx" if model else None
        if path is None or not path.exists():
            found = sorted(folder.glob("*.onnx")) if folder.exists() else []
            if model:
                print(f"Voice file not found: {path}." + (" Using another one." if found else ""))
            path = found[0] if found else None
        if path is not None:
            try:
                voice = PiperSpeech(path, volume, speed=float(choice.get("speed", 1.0)),
                                    cache_dir=folder / "cache")
                print(f"Voice: {voice.name}")
                return voice
            except Exception as exc:
                print(f"Piper voice failed ({exc}). Using the Windows voice. "
                      f"Run Setup voice in the launcher, or: pip install piper-tts")
    voice = SapiVoice(True, rate, volume)
    print("Voice: Windows voice")
    return voice
