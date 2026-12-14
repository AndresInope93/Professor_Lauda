"""events: one line of JSON per thing that happens (rev 5.0).

logs\\coach_<date>_<time>_events.jsonl sits next to the summary and the corner table.
Every line has "t" (seconds since the coach started), "st" (iRacing session time, when
connected), "kind" and the details. The summary, Claude's analysis and the dashboard can
all be built from it. Writing never stops the coach: errors are counted, not raised.
"""
from .base import *  # noqa: F401,F403


class EventLog:
    def __init__(self):
        self._file = None
        self.path = None
        self.clock = None            # returns iRacing's session time, set at connect
        self.started = time.perf_counter()
        self.errors = 0
        self.counts = {}

    def open(self, path):
        self.close()
        try:
            self._file = open(path, "w", encoding="utf-8", buffering=1)
            self.path = path
            self.counts = {}
            self.started = time.perf_counter()
        except Exception as exc:
            self._file = None
            print(f"Event log off ({exc})")

    def emit(self, kind, **data):
        self.counts[kind] = self.counts.get(kind, 0) + 1
        if self._file is None:
            return
        try:
            row = {"t": round(time.perf_counter() - self.started, 3), "kind": kind}
            if self.clock is not None:
                try:
                    st = self.clock()
                    if st is not None:
                        row["st"] = round(float(st), 3)
                except Exception:
                    pass
            for key, value in data.items():
                if isinstance(value, float):
                    value = round(value, 4)
                elif isinstance(value, (list, tuple)):
                    value = [round(v, 4) if isinstance(v, float) else v for v in value]
                elif value is not None and not isinstance(value, (int, str, bool, dict)):
                    value = str(value)
                row[key] = value
            self._file.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception:
            self.errors += 1

    def close(self):
        if self._file is not None:
            try:
                self._file.close()
            except Exception:
                pass
        self._file = None


EVENTS = EventLog()
