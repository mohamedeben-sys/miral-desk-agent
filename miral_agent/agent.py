from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .actions import Action
from .control import AgentControl, EscapeWatcher
from .instant import parse_instant_command
from .runlog import RunLog, StepTimer
from .safety import (action_summary, needs_confirmation,
                     sanitized_action_dict, validate_open_target)
from .uia import format_elements, list_foreground_elements

ConfirmFn = Callable[[Action, str], bool]
LogFn = Callable[[str], None]


@dataclass
class RunResult:
    status: str            # done | fail | stopped | max_steps
    summary: str
    steps: int
    history: list[str] = field(default_factory=list)


class Agent:
    """Observe -> Think -> Act -> Verify, one verified step at a time.

    v0.3: stop/pause control, mouse-takeover detection, instant commands
    without the model, screen-change detection, numbered UIA elements,
    inspect zoom, and a JSONL timing log per step.
    """

    def __init__(self, capture, model, executor, *, max_steps: int = 25,
                 confirm_each: bool = False, confirm: ConfirmFn | None = None,
                 log: LogFn = print, run_dir: Path | None = None,
                 step_delay: float = 0.8, control: AgentControl | None = None,
                 change_wait_seconds: float = 5.0, use_uia: bool = True,
                 live: bool = False, save_screenshots: bool = True,
                 max_screenshots: int = 10):
        self.capture = capture
        self.model = model
        self.executor = executor
        self.max_steps = max_steps
        self.confirm_each = confirm_each
        self.confirm = confirm or (lambda action, why: False)
        self.log = log
        self.run_dir = run_dir
        self.step_delay = step_delay
        self.control = control or AgentControl()
        self.change_wait_seconds = change_wait_seconds
        self.use_uia = use_uia
        self.live = live
        self.save_screenshots = save_screenshots
        self.max_screenshots = max(0, max_screenshots)
        self._elements: list = []
        self._runlog = RunLog(run_dir)

    # -- helpers ---------------------------------------------------------
    def _finish(self, result: RunResult) -> RunResult:
        release = getattr(self.executor, "release_all", None)
        if release:
            release()
        if self.run_dir:
            self.run_dir.mkdir(parents=True, exist_ok=True)
            _private_dir(self.run_dir)
            (self.run_dir / "result.json").write_text(
                json.dumps({"status": result.status, "summary": result.summary,
                            "steps": result.steps, "history": result.history},
                           ensure_ascii=False, indent=2), encoding="utf-8")
            _private_file(self.run_dir / "result.json")
        return result

    def _takeover(self) -> bool:
        if not self.live:
            return False
        pos = getattr(self.executor, "mouse_position", lambda: None)()
        detector = getattr(self.executor, "detector", None)
        return bool(pos and detector and detector.check(*pos))

    def _element_name(self, action: Action) -> str:
        if action.type != "click_element":
            return ""
        match = next((e for e in self._elements if e.number == action.element),
                     None)
        return f"{match.control_type} {match.name}".strip() if match else ""

    def _gate_and_execute(self, action: Action, step: int,
                          history: list[str], timer: StepTimer) -> str | None:
        """Safety gate + execute. Returns outcome, or None if refused/stopped."""
        try:
            validate_open_target(action)
        except ValueError as exc:
            self.log(f"⛔ رُفض الإجراء: {exc}")
            history.append(f"step {step}: {action.type} -> refused: {exc}")
            return None
        element_name = self._element_name(action)
        why = needs_confirmation(action, self.confirm_each,
                                 element_name=element_name, live=self.live)
        if why and not self.confirm(
                action, why + "\n\n" + action_summary(action, element_name)):
            return None
        if self.control.stopped:   # stopped while confirming: never execute
            return None
        outcome = self.executor.execute(action)
        timer.mark("execute")
        history.append(
            f"step {step}: {json.dumps(sanitized_action_dict(action), ensure_ascii=False)}"
            f" -> {outcome}")
        return outcome

    # -- main loop -------------------------------------------------------
    def run(self, goal: str) -> RunResult:
        watcher = EscapeWatcher(self.control) if self.live else None
        if watcher:
            watcher.start()   # global Esc on Windows, any focused app
        try:
            return self._run(goal)
        except KeyboardInterrupt:
            self.control.stop("أوقف المستخدم الوكيل بـCtrl+C")
            return self._finish(RunResult("stopped", self.control.stop_reason,
                                          0, []))
        finally:
            if watcher:
                watcher.stop()
            release = getattr(self.executor, "release_all", None)
            if release:
                release()   # hold_key/hold_mouse never stay held

    def _run(self, goal: str) -> RunResult:
        history: list[str] = []
        if self.run_dir:
            self.run_dir.mkdir(parents=True, exist_ok=True)
            _private_dir(self.run_dir)

        instant = parse_instant_command(goal)
        if instant is not None:
            timer = StepTimer()
            self.log(f"[فوري] {instant.type}: {instant.reason}")
            outcome = self._gate_and_execute(instant, 1, history, timer)
            self._runlog.write({"step": 1, "action": instant.type, "instant": True,
                                "outcome": outcome or "refused",
                                "timing_ms": {**timer.marks, "total": timer.total_ms()}})
            if outcome is None:
                return self._finish(RunResult("stopped", "رفض المستخدم الأمر الفوري", 1, history))
            return self._finish(RunResult("done", "نُفّذ الأمر الفوري", 1, history))

        previous_fingerprint = ""
        pending_inspect: Action | None = None
        for step in range(1, self.max_steps + 1):
            if self.control.stopped or not self.control.wait_if_paused():
                return self._finish(RunResult(
                    "stopped", self.control.stop_reason or "أوقف المستخدم الوكيل",
                    step - 1, history))
            if self._takeover():
                self.control.stop("توقّف الوكيل: حرّكتَ الماوس بنفسك")
                return self._finish(RunResult("stopped", self.control.stop_reason,
                                              step - 1, history))
            timer = StepTimer()
            shot = self.capture.capture()
            # Screen-change detection: don't call the model on a stale frame.
            if previous_fingerprint and shot.fingerprint == previous_fingerprint \
                    and pending_inspect is None:
                deadline = time.monotonic() + self.change_wait_seconds
                while time.monotonic() < deadline and not self.control.stopped:
                    time.sleep(0.4)
                    shot = self.capture.capture()
                    if shot.fingerprint != previous_fingerprint:
                        break
                else:
                    self.log("الشاشة لم تتغير؛ أكمل بعد أقصى انتظار")
            if self.control.stopped:
                return self._finish(RunResult(
                    "stopped", self.control.stop_reason or "أوقف المستخدم الوكيل",
                    step - 1, history))
            timer.mark("capture")
            # Fingerprint always from the full frame; an inspect crop must
            # not corrupt change detection for the next full screenshot.
            previous_fingerprint = shot.fingerprint
            if pending_inspect is not None and hasattr(self.capture, "capture_region"):
                a = pending_inspect
                shot = self.capture.capture_region(
                    a.x, a.y, a.x2 if a.x2 is not None else min(1000, a.x + 200),
                    a.y2 if a.y2 is not None else min(1000, a.y + 200))
                pending_inspect = None
            if hasattr(self.executor, "set_capture_region"):
                self.executor.set_capture_region(
                    shot.width, shot.height, shot.left, shot.top)
            if self.run_dir and self.save_screenshots and self.max_screenshots:
                shot.save(self.run_dir / f"step-{step:02d}.png")
                _private_file(self.run_dir / f"step-{step:02d}.png")
                _prune_screenshots(self.run_dir, self.max_screenshots)

            elements = list_foreground_elements() if (self.use_uia and self.live) else []
            self._elements = elements
            if hasattr(self.executor, "elements"):
                self.executor.elements = elements
            if self.control.stopped:   # never call the model after a stop
                return self._finish(RunResult(
                    "stopped", self.control.stop_reason or "أوقف المستخدم الوكيل",
                    step - 1, history))
            try:
                action = self.model.next_action(
                    goal, shot, history, format_elements(elements))
            except TypeError:  # older model signature
                action = self.model.next_action(goal, shot, history)
            timer.mark("model")
            self.log(f"[{step}] {action.type}: {action.reason or action.summary}")
            if action.type in {"done", "fail"}:
                self._runlog.write({"step": step, "action": action.type,
                                    "outcome": action.summary,
                                    "timing_ms": {**timer.marks, "total": timer.total_ms()}})
                return self._finish(RunResult(action.type,
                                              action.summary or action.reason,
                                              step, history))
            outcome = self._gate_and_execute(action, step, history, timer)
            self._runlog.write({"step": step, "action": action.type,
                                "reason": sanitized_action_dict(action).get("reason", ""),
                                "outcome": outcome or "refused",
                                "timing_ms": {**timer.marks, "total": timer.total_ms()}})
            if outcome is None:
                return self._finish(RunResult(
                    "stopped", "رفض المستخدم الإجراء", step, history))
            if action.type == "inspect":
                pending_inspect = action
            time.sleep(self.step_delay)
        return self._finish(RunResult(
            "max_steps", "وصل الوكيل إلى الحد الأقصى للخطوات",
            self.max_steps, history))


def _private_dir(path: Path) -> None:
    if os.name != "nt":
        try:
            path.chmod(0o700)
        except OSError:
            pass


def _private_file(path: Path) -> None:
    if os.name != "nt":
        try:
            path.chmod(0o600)
        except OSError:
            pass


def _prune_screenshots(run_dir: Path, keep: int) -> None:
    shots = sorted(run_dir.glob("step-*.png"))
    for old in shots[:-keep] if keep else shots:
        try:
            old.unlink()
        except OSError:
            pass
