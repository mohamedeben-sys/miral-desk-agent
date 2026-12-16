"""Run control: stop / pause / resume, double-Esc, mouse-takeover detection."""
from __future__ import annotations

import threading
import time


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
        """Two Esc presses within 0.6s stop the agent. Returns True if stopped."""
        now = time.monotonic() if now is None else now
        if now - self._last_esc <= 0.6:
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
