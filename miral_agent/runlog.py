"""JSONL step timing log + replay table. Logs live in the user data dir."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path


class StepTimer:
    def __init__(self):
        self.marks: dict[str, float] = {}
        self._t0 = time.perf_counter()

    def mark(self, phase: str) -> None:
        self.marks[phase] = round((time.perf_counter() - self._t0) * 1000, 1)

    def total_ms(self) -> float:
        return round((time.perf_counter() - self._t0) * 1000, 1)


class RunLog:
    def __init__(self, run_dir: Path | None):
        self.path = (run_dir / "steps.jsonl") if run_dir else None
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if os.name != "nt":
                try:
                    self.path.parent.chmod(0o700)
                except OSError:
                    pass

    def write(self, record: dict) -> None:
        if not self.path:
            return
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        if os.name != "nt":
            try:
                self.path.chmod(0o600)
            except OSError:
                pass


def latest_run_dir(runs_root: Path) -> Path | None:
    if not runs_root.exists():
        return None
    dirs = [d for d in runs_root.iterdir() if d.is_dir()]
    return max(dirs, key=lambda d: d.name) if dirs else None


def replay_table(run_dir: Path) -> str:
    path = run_dir / "steps.jsonl"
    if not path.exists():
        return f"لا سجل خطوات في {run_dir}"
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    lines = [f"تشغيل {run_dir.name}: {len(rows)} خطوة",
             f"{'#':>3}  {'الإجراء':<14} {'التقاط':>8} {'نموذج':>8} {'تنفيذ':>8} {'المجموع':>9}  النتيجة"]
    for r in rows:
        t = r.get("timing_ms", {})
        lines.append(
            f"{r.get('step', ''):>3}  {str(r.get('action', '')):<14} "
            f"{t.get('capture', 0):>7.0f}م {t.get('model', 0):>7.0f}م "
            f"{t.get('execute', 0):>7.0f}م {t.get('total', 0):>8.0f}م  "
            f"{r.get('outcome', '')}")
    result = run_dir / "result.json"
    if result.exists():
        try:
            data = json.loads(result.read_text(encoding="utf-8"))
            lines.append(f"النتيجة: {data.get('status')} — {data.get('summary')}")
        except ValueError:
            pass
    return "\n".join(lines)
