from __future__ import annotations

import os
import subprocess
import sys
import time

from .actions import Action, to_pixels


class DryRunExecutor:
    """Records actions without touching the real mouse or keyboard."""

    def __init__(self, width: int = 1920, height: int = 1080):
        self.width, self.height = width, height
        self.executed: list[Action] = []

    def screen_size(self) -> tuple[int, int]:
        return self.width, self.height

    def execute(self, action: Action) -> str:
        self.executed.append(action)
        if action.x is not None and action.y is not None:
            px, py = to_pixels(action.x, action.y, self.width, self.height)
            return f"[dry-run] {action.type} at pixel ({px}, {py})"
        return f"[dry-run] {action.type}"


class RealExecutor:
    """Execute actions with PyAutoGUI. The corner failsafe stays enabled:
    slam the mouse into a screen corner to abort immediately."""

    def __init__(self):
        try:
            import pyautogui
        except ImportError as exc:
            raise RuntimeError(
                "Missing dependency. Install it with: pip install -r requirements.txt"
            ) from exc
        self.gui = pyautogui
        self.gui.FAILSAFE = True
        self.gui.PAUSE = 0.15

    def screen_size(self) -> tuple[int, int]:
        size = self.gui.size()
        return int(size.width), int(size.height)

    def execute(self, action: Action) -> str:
        gui = self.gui
        width, height = self.screen_size()
        point = None
        if action.x is not None and action.y is not None:
            point = to_pixels(action.x, action.y, width, height)
        kind = action.type
        if kind == "move":
            gui.moveTo(*point, duration=0.25)
        elif kind == "click":
            gui.click(*point)
        elif kind == "double_click":
            gui.doubleClick(*point)
        elif kind == "right_click":
            gui.rightClick(*point)
        elif kind == "type":
            gui.write(action.text, interval=0.01)
        elif kind == "key":
            gui.press(action.key)
        elif kind == "hotkey":
            gui.hotkey(*action.keys)
        elif kind == "scroll":
            if point:
                gui.moveTo(*point, duration=0.15)
            gui.scroll(action.amount or -5)
        elif kind == "wait":
            time.sleep(action.seconds or 1.0)
        elif kind == "open_app":
            self._open_app(action.app)
        elif kind in {"done", "fail"}:
            pass
        else:  # pragma: no cover - validate() already guards this
            raise ValueError(f"Unsupported action: {kind}")
        return f"executed {kind}" + (f" at {point}" if point else "")

    @staticmethod
    def _open_app(app: str) -> None:
        if sys.platform.startswith("win"):
            os.startfile(app)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-a", app])
        else:
            subprocess.Popen([app])
