"""
Key test for the macro pad
==========================
Shows what Windows receives when you press a key or turn a knob, so the
agent can be mapped to your pad. It only listens; it does not block or
change any key. Offline, nothing to install.

Run
  python keytest.py

Then, slowly and one at a time:
  1. Press each of the 12 keys, left to right, top row first.
  2. Turn knob 1 (top) right a few clicks, then left a few clicks.
  3. Press knob 1 down like a button.
  4. Do the same for knob 2 (bottom).
Press Esc (or Ctrl+C) when done. Everything is saved to keytest_log.txt
next to this script.
"""

import ctypes
import ctypes.wintypes as wt
import sys
import time
from pathlib import Path

if sys.platform != "win32":
    sys.exit("This script only runs on Windows.")

user32 = ctypes.WinDLL("user32", use_last_error=True)

WH_KEYBOARD_LL = 13
WM_KEYDOWN, WM_SYSKEYDOWN = 0x0100, 0x0104
PM_REMOVE = 1
VK_ESCAPE = 0x1B
LRESULT = ctypes.c_ssize_t


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_void_p)]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wt.HHOOK]
user32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]

NAMES = {0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x10: "Shift", 0x11: "Ctrl", 0x12: "Alt",
         0x1B: "Esc", 0x20: "Space", 0x21: "Page Up", 0x22: "Page Down", 0x23: "End", 0x24: "Home",
         0x25: "Left arrow", 0x26: "Up arrow", 0x27: "Right arrow", 0x28: "Down arrow",
         0x2D: "Insert", 0x2E: "Delete", 0x5B: "Windows key",
         0xA0: "Left Shift", 0xA1: "Right Shift", 0xA2: "Left Ctrl", 0xA3: "Right Ctrl",
         0xA4: "Left Alt", 0xA5: "Right Alt",
         0xAD: "Volume MUTE (media key)", 0xAE: "Volume DOWN (media key)", 0xAF: "Volume UP (media key)",
         0xB0: "Next track (media key)", 0xB1: "Previous track (media key)",
         0xB2: "Stop (media key)", 0xB3: "Play/Pause (media key)"}
for code in range(0x30, 0x3A):
    NAMES[code] = f"Digit {chr(code)}"
for code in range(0x41, 0x5B):
    NAMES[code] = f"Letter {chr(code)}"
for code in range(0x60, 0x6A):
    NAMES[code] = f"Numpad {code - 0x60}"
for code in range(0x70, 0x88):
    NAMES[code] = f"F{code - 0x6F}"

log_path = Path(__file__).resolve().parent / "keytest_log.txt"
log = open(log_path, "w", encoding="utf-8")
count = 0
done = False


def on_key(n_code, w_param, l_param):
    global count, done
    if n_code >= 0 and w_param in (WM_KEYDOWN, WM_SYSKEYDOWN):
        info = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
        vk = info.vkCode
        if vk == VK_ESCAPE:
            done = True
        else:
            count += 1
            line = f"{count:>3}. code {vk:>3} (0x{vk:02X})  {NAMES.get(vk, 'unnamed key')}"
            print(line)
            log.write(line + "\n")
            log.flush()
    return user32.CallNextHookEx(None, n_code, w_param, l_param)


callback = HOOKPROC(on_key)          # keep a reference so it is not garbage-collected
hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, callback, None, 0)
if not hook:
    sys.exit(f"Could not start listening (Windows error {ctypes.get_last_error()}).")

print(__doc__)
print("Listening... press Esc when done.\n")
msg = wt.MSG()
try:
    while not done:
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
            pass
        time.sleep(0.005)
except KeyboardInterrupt:
    pass
finally:
    user32.UnhookWindowsHookEx(hook)
    log.close()
    print(f"\n{count} key events saved to {log_path}")
