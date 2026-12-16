"""Run control: stop / pause / resume, double-Esc, mouse-takeover detection."""
from __future__ import annotations

import sys
import threading
import time
from typing import Callable


class AgentControl:
    def __init__(self):
        self._stop = threading.Event()
        self._paused = threading.Event()  # set = paused
        self._last_esc = 0.0
        self.stop_reason = ""

    def stop(self, reason: str = "أوقف المستخدم الوكيل") -> None:
        self.stop_reason = reason
        self._paused.clear()
        self._stop.set()

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    @property
    def paused(self) -> bool:
        return self._paused.is_set()

    def toggle_pause(self) -> bool:
        if self._paused.is_set():
            self._paused.clear()
        else:
            self._paused.set()
        return self._paused.is_set()

    def press_escape(self, now: float | None = None) -> bool:
        """Two Esc presses within 0.6s stop the agent. Returns True if stopped.

        Presses closer than 70ms are treated as the same physical press
        reported twice (GUI binding + global watcher), not as a double Esc.
        """
        now = time.monotonic() if now is None else now
        if self._last_esc and now - self._last_esc < 0.07:
            return False
        if self._last_esc and now - self._last_esc <= 0.6:
            self.stop("أوقف المستخدم الوكيل بـEsc مرتين")
            return True
        self._last_esc = now
        return False

    def wait_if_paused(self, poll: float = 0.1) -> bool:
        """Block while paused. Returns False if stopped meanwhile."""
        while self._paused.is_set() and not self._stop.is_set():
            time.sleep(poll)
        return not self._stop.is_set()


class MouseTakeoverDetector:
    """Detects the user moving the mouse away from where the agent left it.

    The executor reports every position it moves to via note_agent_position();
    a later observed position far from that point means the user took over.
    """

    def __init__(self, threshold_px: int = 60):
        self.threshold = threshold_px
        self._expected: tuple[int, int] | None = None

    def note_agent_position(self, x: int, y: int) -> None:
        self._expected = (int(x), int(y))

    def check(self, x: int, y: int) -> bool:
        """True if the user appears to have taken over the mouse."""
        if self._expected is None:
            return False
        dx, dy = x - self._expected[0], y - self._expected[1]
        return (dx * dx + dy * dy) ** 0.5 > self.threshold


def _windows_escape_down() -> bool:
    """True while Esc is physically down, whatever window has focus."""
    import ctypes
    return bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)  # VK_ESCAPE


class EscapeWatcher:
    """Poll Esc globally on Windows (ctypes, no heavy dependency).

    Works during live execution even when focus is on the target app.
    ``key_state`` is injectable for tests; on non-Windows without an
    injected callable, start() is a no-op returning False.
    """

    def __init__(self, control: AgentControl,
                 key_state: Callable[[], bool] | None = None,
                 poll_seconds: float = 0.03):
        self.control = control
        if key_state is None and sys.platform.startswith("win"):
            key_state = _windows_escape_down
        self.key_state = key_state
        self.poll_seconds = poll_seconds
        self._was_down = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def poll_once(self, now: float | None = None) -> bool:
        """One poll; edge-triggered so holding Esc counts as one press."""
        if self.key_state is None:
            return False
        try:
            down = bool(self.key_state())
        except Exception:
            return False
        pressed = down and not self._was_down
        self._was_down = down
        if pressed:
            return self.control.press_escape(now)
        return False

    def _loop(self) -> None:
        while not self._stop.is_set() and not self.control.stopped:
            self.poll_once()
            self._stop.wait(self.poll_seconds)

    def start(self) -> bool:
        if self.key_state is None or self._thread is not None:
            return False
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="miraldesk-esc-watcher")
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
