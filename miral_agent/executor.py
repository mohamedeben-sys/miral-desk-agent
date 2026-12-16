from __future__ import annotations

import os
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

from .actions import Action, to_pixels
from .control import MouseTakeoverDetector
from .instant import resolve_app_name
from .safety import validate_open_target

CLICK_ACTIONS = {"click", "double_click", "right_click", "middle_click",
                 "drag", "click_element", "hold_mouse", "point"}


class DryRunExecutor:
    """Records actions without touching the real mouse or keyboard."""

    def __init__(self, width: int = 1920, height: int = 1080,
                 left: int = 0, top: int = 0):
        self.width, self.height = width, height
        self.left, self.top = left, top
        self.executed: list[Action] = []
        self.detector = MouseTakeoverDetector()

    def set_capture_region(self, width: int, height: int,
                           left: int = 0, top: int = 0) -> None:
        """Geometry of the screenshot the model is looking at."""
        self.width, self.height, self.left, self.top = width, height, left, top

    def screen_size(self) -> tuple[int, int]:
        return self.width, self.height

    def mouse_position(self) -> tuple[int, int] | None:
        return None

    def execute(self, action: Action) -> str:
        self.executed.append(action)
        if action.x is not None and action.y is not None:
            px, py = to_pixels(action.x, action.y, self.width, self.height,
                               self.left, self.top)
            self.detector.note_agent_position(px, py)
            return f"[dry-run] {action.type} at pixel ({px}, {py})"
        return f"[dry-run] {action.type}"


class RealExecutor:
    """PyAutoGUI execution. Corner failsafe stays enabled. A marker callback
    (marker(x, y)) shows where a click will land, just before it lands."""

    def __init__(self, marker=None, elements=None):
        try:
            import pyautogui
        except ImportError as exc:
            raise RuntimeError(
                "Missing dependency. Install it with: pip install -r requirements.txt"
            ) from exc
        self.gui = pyautogui
        self.gui.FAILSAFE = True
        self.gui.PAUSE = 0.15
        self.marker = marker
        self.elements = elements or []   # last UIA enumeration (#N)
        self.detector = MouseTakeoverDetector()
        self._held_keys: set[str] = set()
        # Geometry (width, height, left, top) of the captured region the
        # model's normalized coordinates refer to; None = primary screen.
        self._region: tuple[int, int, int, int] | None = None

    def set_capture_region(self, width: int, height: int,
                           left: int = 0, top: int = 0) -> None:
        self._region = (int(width), int(height), int(left), int(top))

    def _geometry(self) -> tuple[int, int, int, int]:
        if self._region is not None:
            return self._region
        width, height = self.screen_size()
        return width, height, 0, 0

    def screen_size(self) -> tuple[int, int]:
        size = self.gui.size()
        return int(size.width), int(size.height)

    def mouse_position(self) -> tuple[int, int] | None:
        try:
            pos = self.gui.position()
            return int(pos.x), int(pos.y)
        except Exception:
            return None

    def _mark(self, point) -> None:
        if self.marker and point:
            try:
                self.marker(point[0], point[1])
                time.sleep(0.45)
            except Exception:
                pass

    def execute(self, action: Action) -> str:
        gui = self.gui
        width, height, left, top = self._geometry()
        point = None
        if action.x is not None and action.y is not None:
            point = to_pixels(action.x, action.y, width, height, left, top)
        kind = action.type
        if kind in CLICK_ACTIONS and point:
            self._mark(point)
        if kind == "move" or kind == "point":
            gui.moveTo(*point, duration=0.25)
        elif kind == "click":
            gui.click(*point)
        elif kind == "double_click":
            gui.doubleClick(*point)
        elif kind == "right_click":
            gui.rightClick(*point)
        elif kind == "middle_click":
            gui.middleClick(*point)
        elif kind == "drag":
            end = to_pixels(action.x2, action.y2, width, height, left, top)
            gui.moveTo(*point, duration=0.2)
            gui.dragTo(*end, duration=0.6, button="left")
            point = end
        elif kind == "click_element":
            point = self._click_element(action)
        elif kind == "hold_mouse":
            gui.moveTo(*point, duration=0.2)
            gui.mouseDown()
        elif kind == "release_mouse":
            gui.mouseUp()
        elif kind == "type":
            self._type_text(action.text)
        elif kind == "key":
            gui.press(action.key)
        elif kind == "hotkey":
            gui.hotkey(*action.keys)
        elif kind == "hold_key":
            gui.keyDown(action.key)
            self._held_keys.add(action.key)
        elif kind == "release_key":
            gui.keyUp(action.key)
            self._held_keys.discard(action.key)
        elif kind == "scroll":
            if point:
                gui.moveTo(*point, duration=0.15)
            gui.scroll(action.amount or -5)
        elif kind == "wait":
            time.sleep(action.seconds or 1.0)
        elif kind == "inspect":
            pass  # handled by the agent loop (zoomed screenshot next step)
        elif kind == "open_app":
            validate_open_target(action)
            self._open_app(resolve_app_name(action.app))
        elif kind == "open_url":
            webbrowser.open(action.url)
        elif kind == "open_folder":
            validate_open_target(action)
            self._open_folder(action.path)
        elif kind in {"done", "fail"}:
            pass
        else:
            raise ValueError(f"Unsupported action: {kind}")
        pos = self.mouse_position()
        if pos:
            self.detector.note_agent_position(*pos)
        return f"executed {kind}" + (f" at {point}" if point else "")

    def _click_element(self, action: Action) -> tuple[int, int]:
        from .uia import revalidate

        match = next((e for e in self.elements if e.number == action.element), None)
        if match is None:
            raise RuntimeError(f"العنصر #{action.element} غير موجود في القائمة الأخيرة")
        fresh = revalidate(match)
        if fresh is None:
            raise RuntimeError(f"تغيّر العنصر #{action.element} قبل التنفيذ، أُلغي النقر")
        self._mark((fresh.x, fresh.y))
        self.gui.click(fresh.x, fresh.y)
        return fresh.x, fresh.y

    def _type_text(self, text: str) -> None:
        """Unicode/Arabic-safe typing: paste via clipboard, restore it after.
        Plain ASCII uses direct typing."""
        if text.isascii():
            self.gui.write(text, interval=0.01)
            return
        previous = self._clipboard_get()
        try:
            self._clipboard_set(text)
            self.gui.hotkey("ctrl", "v")
            time.sleep(0.15)
        finally:
            if previous is not None:
                self._clipboard_set(previous)

    @staticmethod
    def _clipboard_get() -> str | None:
        try:
            import tkinter as tk
            root = tk.Tk()
            root.withdraw()
            try:
                return root.clipboard_get()
            finally:
                root.destroy()
        except Exception:
            return None

    @staticmethod
    def _clipboard_set(text: str) -> None:
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        root.clipboard_clear()
        root.clipboard_append(text)
        root.update()
        root.destroy()

    def release_all(self) -> None:
        for key in list(self._held_keys):
            try:
                self.gui.keyUp(key)
            except Exception:
                pass
        self._held_keys.clear()
        try:
            self.gui.mouseUp()
        except Exception:
            pass

    @staticmethod
    def _open_app(app: str) -> None:
        if sys.platform.startswith("win"):
            os.startfile(app)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-a", app])
        else:
            subprocess.Popen([app])

    @staticmethod
    def _open_folder(path: str) -> None:
        folder = str(Path(path).expanduser())
        if sys.platform.startswith("win"):
            os.startfile(folder)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", folder])
        else:
            subprocess.Popen(["xdg-open", folder])
