"""Easy Arabic desktop window: connect a vision model, write a goal, run."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, scrolledtext, ttk

from . import __version__
from .actions import Action
from .agent import Agent
from .capture import MockCapture, ScreenCapture
from .config import Config, load_saved_config, save_config
from .executor import DryRunExecutor, RealExecutor
from .model import MockModel, VisionModel

PRESETS = {
    "OpenAI": "https://api.openai.com/v1",
    "Ollama محلي (مجاني)": "http://localhost:11434/v1",
    "مخصص": "",
}


class MiralDeskApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.log_queue: queue.Queue[str] = queue.Queue()
        root.title(f"MiralDesk {__version__} — وكيل ميرال")
        root.geometry("760x640")
        root.minsize(640, 520)

        config = load_saved_config()
        frame = ttk.Frame(root, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="🤖 MiralDesk — يرى الشاشة ويعمل عنك بأمان",
                  font=("Segoe UI", 16, "bold")).pack(anchor="w", pady=(0, 12))

        self.preset = tk.StringVar(value="OpenAI")
        self.base_url = tk.StringVar(value=config.base_url)
        self.model = tk.StringVar(value=config.model)
        self.api_key = tk.StringVar(value=config.api_key)
        self.goal = tk.StringVar()
        self.live = tk.BooleanVar(value=False)
        self.mock = tk.BooleanVar(value=False)

        grid = ttk.Frame(frame)
        grid.pack(fill="x")
        rows = [
            ("مزود النموذج", ttk.Combobox(grid, textvariable=self.preset,
                                           values=list(PRESETS), state="readonly")),
            ("رابط الاتصال", ttk.Entry(grid, textvariable=self.base_url)),
            ("اسم نموذج الرؤية", ttk.Entry(grid, textvariable=self.model)),
            ("مفتاح API (يبقى على جهازك)", ttk.Entry(grid, textvariable=self.api_key, show="•")),
            ("الهدف", ttk.Entry(grid, textvariable=self.goal)),
        ]
        for i, (label, widget) in enumerate(rows):
            ttk.Label(grid, text=label).grid(row=i, column=0, sticky="w", pady=4, padx=(0, 10))
            widget.grid(row=i, column=1, sticky="ew", pady=4)
        grid.columnconfigure(1, weight=1)
        rows[0][1].bind("<<ComboboxSelected>>", self._apply_preset)

        options = ttk.Frame(frame)
        options.pack(fill="x", pady=10)
        ttk.Checkbutton(options, text="تنفيذ حقيقي للماوس ولوحة المفاتيح",
                        variable=self.live).pack(side="left", padx=(0, 16))
        ttk.Checkbutton(options, text="تجربة دون نموذج (Mock)",
                        variable=self.mock).pack(side="left")

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=(0, 10))
        self.run_button = ttk.Button(buttons, text="▶ تشغيل الوكيل", command=self._run)
        self.run_button.pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="💾 حفظ الربط", command=self._save).pack(side="left")
        ttk.Label(buttons, text="الإيقاف الفوري: حرّك الماوس إلى زاوية الشاشة").pack(side="right")

        self.log_box = scrolledtext.ScrolledText(frame, height=16, wrap="word")
        self.log_box.pack(fill="both", expand=True)
        self._log("جاهز. جرّب أولًا وضع Mock أو الوضع التجريبي قبل التنفيذ الحقيقي.")
        self.root.after(150, self._drain_log)

    def _apply_preset(self, _event=None):
        url = PRESETS.get(self.preset.get(), "")
        if url:
            self.base_url.set(url)

    def _config(self) -> Config:
        return Config(base_url=self.base_url.get().strip().rstrip("/"),
                      api_key=self.api_key.get().strip(),
                      model=self.model.get().strip())

    def _save(self):
        save_config(self._config())
        messagebox.showinfo("MiralDesk", "حُفظ الربط على هذا الكمبيوتر فقط.")

    def _log(self, text: str):
        self.log_queue.put(text)

    def _drain_log(self):
        while True:
            try:
                line = self.log_queue.get_nowait()
            except queue.Empty:
                break
            self.log_box.insert("end", line + "\n")
            self.log_box.see("end")
        self.root.after(150, self._drain_log)

    def _confirm(self, action: Action, why: str) -> bool:
        # Called from the worker thread; marshal the dialog to the UI thread.
        answer: queue.Queue[bool] = queue.Queue()
        self.root.after(0, lambda: answer.put(messagebox.askyesno(
            "موافقة لازمة", f"{why}\n\n{action.type}: {action.reason}\n\nتنفيذ؟")))
        return answer.get()

    def _run(self):
        goal = self.goal.get().strip() or "هدف تجريبي"
        config = self._config()
        save_config(config)
        self.run_button.configure(state="disabled")
        threading.Thread(target=self._worker, args=(goal, config), daemon=True).start()

    def _worker(self, goal: str, config: Config):
        try:
            if self.mock.get():
                capture, model = MockCapture(), MockModel()
            else:
                capture = ScreenCapture(config.screenshot_max_width)
                model = VisionModel(config)
            executor = RealExecutor() if self.live.get() else DryRunExecutor()
            run_dir = Path("runs") / datetime.now().strftime("%Y%m%d-%H%M%S")
            agent = Agent(capture, model, executor,
                          confirm_each=self.live.get(), confirm=self._confirm,
                          log=self._log, run_dir=run_dir,
                          step_delay=config.step_delay)
            result = agent.run(goal)
            self._log(f"\nالنتيجة: {result.status} — {result.summary}")
            self._log(f"سجل التشغيل: {run_dir}")
        except Exception as exc:  # surface setup errors in the window
            self._log(f"\nخطأ: {exc}")
        finally:
            self.root.after(0, lambda: self.run_button.configure(state="normal"))


def main() -> int:
    root = tk.Tk()
    MiralDeskApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
