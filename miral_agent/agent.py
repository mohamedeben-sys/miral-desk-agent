from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .actions import Action
from .safety import needs_confirmation

ConfirmFn = Callable[[Action, str], bool]
LogFn = Callable[[str], None]


@dataclass
class RunResult:
    status: str            # done | fail | stopped | max_steps
    summary: str
    steps: int
    history: list[str] = field(default_factory=list)


class Agent:
    """Observe -> Think -> Act -> Verify, one verified step at a time."""

    def __init__(self, capture, model, executor, *, max_steps: int = 25,
                 confirm_each: bool = False, confirm: ConfirmFn | None = None,
                 log: LogFn = print, run_dir: Path | None = None,
                 step_delay: float = 0.8):
        self.capture = capture
        self.model = model
        self.executor = executor
        self.max_steps = max_steps
        self.confirm_each = confirm_each
        self.confirm = confirm or (lambda action, why: False)
        self.log = log
        self.run_dir = run_dir
        self.step_delay = step_delay

    def run(self, goal: str) -> RunResult:
        history: list[str] = []
        if self.run_dir:
            self.run_dir.mkdir(parents=True, exist_ok=True)
        for step in range(1, self.max_steps + 1):
            shot = self.capture.capture()                       # Observe
            if self.run_dir:
                shot.save(self.run_dir / f"step-{step:02d}.png")
            action = self.model.next_action(goal, shot, history)  # Think
            self.log(f"[{step}] {action.type}: {action.reason or action.summary}")
            if action.type in {"done", "fail"}:
                result = RunResult(action.type, action.summary or action.reason,
                                   step, history)
                self._save_log(result)
                return result
            why = needs_confirmation(action, self.confirm_each)
            if why and not self.confirm(action, why):
                result = RunResult("stopped", f"رفض المستخدم الإجراء: {why}",
                                   step, history)
                self._save_log(result)
                return result
            outcome = self.executor.execute(action)             # Act
            history.append(f"step {step}: {json.dumps(action.to_dict(), ensure_ascii=False)} -> {outcome}")
            time.sleep(self.step_delay)                         # Verify next loop
        result = RunResult("max_steps", "وصل الوكيل إلى الحد الأقصى للخطوات",
                           self.max_steps, history)
        self._save_log(result)
        return result

    def _save_log(self, result: RunResult) -> None:
        if self.run_dir:
            (self.run_dir / "result.json").write_text(
                json.dumps({"status": result.status, "summary": result.summary,
                            "steps": result.steps, "history": result.history},
                           ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
