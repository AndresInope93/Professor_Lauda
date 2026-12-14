"""keys: from coach_rev4.6.py (rev 5.0 split)."""
from .base import *  # noqa: F401,F403


def key_code(name):
    """'B' -> 66, '4' -> 52, 'F13' -> 124. Returns None if not understood."""
    name = str(name).strip().upper()
    if len(name) == 1 and (name.isalpha() or name.isdigit()):
        return ord(name)
    if name.startswith("F") and name[1:].isdigit() and 1 <= int(name[1:]) <= 24:
        return 0x6F + int(name[1:])
    return None


class Keys:
    """Listens for the keypad in the background, even while iRacing has focus.
    It never blocks or changes a key; it only notes that it was pressed."""

    def __init__(self, mapping):
        self.actions = {}
        for name, action in mapping.items():
            code = key_code(name)
            if code is None:
                print(f"keys.json: key '{name}' not understood, ignored")
            else:
                self.actions[code] = action
        self.events = deque()
        self._thread_id = None
        self._thread = None

    def start(self):
        if sys.platform != "win32" or not self.actions:
            return
        self._thread = threading.Thread(target=self._listen, daemon=True)
        self._thread.start()

    def _listen(self):
        try:
            import ctypes.wintypes as wt
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            lresult = ctypes.c_ssize_t

            class KBDLLHOOKSTRUCT(ctypes.Structure):
                _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD),
                            ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_void_p)]

            hookproc = ctypes.WINFUNCTYPE(lresult, ctypes.c_int, wt.WPARAM, wt.LPARAM)
            user32.SetWindowsHookExW.argtypes = [ctypes.c_int, hookproc, wt.HINSTANCE, wt.DWORD]
            user32.SetWindowsHookExW.restype = wt.HHOOK
            user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
            user32.CallNextHookEx.restype = lresult
            user32.UnhookWindowsHookEx.argtypes = [wt.HHOOK]
            user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
            user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
            user32.GetAsyncKeyState.restype = ctypes.c_short

            def on_key(n_code, w_param, l_param):
                if n_code >= 0 and w_param in (0x0100, 0x0104):          # key down
                    code = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents.vkCode
                    action = self.actions.get(code)
                    ctrl_or_alt = (user32.GetAsyncKeyState(0x11) | user32.GetAsyncKeyState(0x12)) & 0x8000
                    if action and not ctrl_or_alt:
                        self.events.append(action)
                return user32.CallNextHookEx(None, n_code, w_param, l_param)

            callback = hookproc(on_key)
            hook = user32.SetWindowsHookExW(13, callback, None, 0)       # low-level keyboard
            if not hook:
                print(f"Keypad controls off (Windows error {ctypes.get_last_error()}).")
                return
            self._thread_id = kernel32.GetCurrentThreadId()
            msg = wt.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
            user32.UnhookWindowsHookEx(hook)
        except Exception as exc:
            print(f"Keypad controls off ({exc}).")

    def stop(self):
        if self._thread_id is not None:
            ctypes.WinDLL("user32").PostThreadMessageW(self._thread_id, 0x0012, 0, 0)   # quit

    def poll(self):
        while self.events:
            yield self.events.popleft()
