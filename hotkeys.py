import ctypes
import os
import queue
import threading
from typing import Callable, Dict, Optional, Tuple


MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012


def parse_hotkey(hotkey_str: str) -> Optional[Tuple[int, int]]:
    """Parses strings like 'Ctrl+Alt+F1', 'F13', 'Ctrl+Shift+B' into (modifiers, vk)."""
    if not hotkey_str:
        return None
    parts = [p.strip() for p in hotkey_str.split("+") if p.strip()]
    if not parts:
        return None

    mods = 0
    key_token = parts[-1].upper()
    for mod in parts[:-1]:
        m = mod.upper()
        if m in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif m == "ALT":
            mods |= MOD_ALT
        elif m == "SHIFT":
            mods |= MOD_SHIFT
        elif m in ("WIN", "SUPER"):
            mods |= MOD_WIN

    vk: Optional[int] = None
    if key_token.startswith("F") and key_token[1:].isdigit():
        f_num = int(key_token[1:])
        if 1 <= f_num <= 24:
            vk = 0x70 + (f_num - 1)
    elif len(key_token) == 1 and ("A" <= key_token <= "Z" or "0" <= key_token <= "9"):
        vk = ord(key_token)
    else:
        special = {
            "SPACE": 0x20,
            "ENTER": 0x0D,
            "ESC": 0x1B,
            "TAB": 0x09,
            "INSERT": 0x2D,
            "DELETE": 0x2E,
            "HOME": 0x24,
            "END": 0x23,
            "PAGEUP": 0x21,
            "PAGEDOWN": 0x22,
        }
        vk = special.get(key_token)

    if vk is None:
        return None
    return (mods | MOD_NOREPEAT, vk)


class WindowsHotkeyManager:
    """Global hotkey listener using Win32 RegisterHotKey (no external package needed)."""

    def __init__(self):
        self._callbacks: Dict[int, Callable[[], None]] = {}
        self._thread: Optional[threading.Thread] = None
        self._thread_id: Optional[int] = None
        self._ready = threading.Event()
        self._bindings: Dict[str, Tuple[str, Callable[[], None]]] = {}
        self._failed: Dict[str, str] = {}

    def set_bindings(self, bindings: Dict[str, Tuple[str, Callable[[], None]]]) -> Dict[str, str]:
        self.stop()
        self._bindings = dict(bindings)
        self._failed = {}
        if os.name != "nt" or not self._bindings:
            return self._failed

        self._ready.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)
        return dict(self._failed)

    def _run_loop(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()
        self._callbacks.clear()

        hk_id = 1
        for action_id, (hk_str, cb) in self._bindings.items():
            parsed = parse_hotkey(hk_str)
            if not parsed:
                self._failed[action_id] = f"書式不正: {hk_str}"
                continue
            mods, vk = parsed
            ok = user32.RegisterHotKey(None, hk_id, mods, vk)
            if ok:
                self._callbacks[hk_id] = cb
                hk_id += 1
            else:
                self._failed[action_id] = f"登録失敗(他アプリと競合の可能性): {hk_str}"

        self._ready.set()

        class MSG(ctypes.Structure):
            _fields_ = [
                ("hwnd", ctypes.c_void_p),
                ("message", ctypes.c_uint),
                ("wParam", ctypes.c_size_t),
                ("lParam", ctypes.c_ssize_t),
                ("time", ctypes.c_uint),
                ("pt_x", ctypes.c_long),
                ("pt_y", ctypes.c_long),
            ]

        msg = MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                cb = self._callbacks.get(int(msg.wParam))
                if cb:
                    try:
                        cb()
                    except Exception:
                        pass

        for rid in list(self._callbacks.keys()):
            user32.UnregisterHotKey(None, rid)
        self._callbacks.clear()

    def stop(self) -> None:
        if os.name == "nt" and self._thread is not None and self._thread_id is not None:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
                self._thread.join(timeout=1.0)
            except Exception:
                pass
        self._thread = None
        self._thread_id = None


class HoldKeyWatcher:
    """Polls GetAsyncKeyState on Windows so hold-to-beep triggers while a hotkey is held down."""

    def __init__(self, on_change: Callable[[bool], None]):
        self.on_change = on_change
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._mods = 0
        self._vk: Optional[int] = None
        self._is_down = False

    def start(self, hotkey_str: str) -> bool:
        self.stop()
        parsed = parse_hotkey(hotkey_str)
        if not parsed or os.name != "nt":
            return False
        mods, vk = parsed
        self._mods = mods & ~MOD_NOREPEAT
        self._vk = vk
        self._is_down = False
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()
        return True

    def _poll_loop(self) -> None:
        user32 = ctypes.windll.user32
        while not self._stop_event.is_set():
            if self._vk is not None:
                down = (user32.GetAsyncKeyState(self._vk) & 0x8000) != 0
                if down and (self._mods & MOD_CONTROL):
                    down = (user32.GetAsyncKeyState(0x11) & 0x8000) != 0
                if down and (self._mods & MOD_ALT):
                    down = (user32.GetAsyncKeyState(0x12) & 0x8000) != 0
                if down and (self._mods & MOD_SHIFT):
                    down = (user32.GetAsyncKeyState(0x10) & 0x8000) != 0
                if down != self._is_down:
                    self._is_down = down
                    try:
                        self.on_change(down)
                    except Exception:
                        pass
            self._stop_event.wait(0.015)

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=0.5)
            self._thread = None
        if self._is_down:
            self._is_down = False
            try:
                self.on_change(False)
            except Exception:
                pass

