"""Easy Arabic desktop window: connect a vision model, write a goal, run."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, scrolledtext, ttk

from . import __version__
from .actions import Action
from .agent import Agent
from .capture import MockCapture, ScreenCapture
from .config import Config, load_saved_config, runs_root, save_config
from .control import AgentControl
from .executor import DryRunExecutor, RealExecutor
from .model import MockModel, VisionModel, ping
from .overlay import countdown_confirm, show_marker
from .providers import by_name, privacy_text, provider_names
from .safety import risk_reason


class MiralDeskApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.control = AgentControl()
        root.title(f"MiralDesk {__version__} — وكيل ميرال")
        root.geometry("780x700")
        root.minsize(660, 560)
        root.bind_all("<Escape>", self._on_escape)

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
        self.privacy = tk.StringVar()

        grid = ttk.Frame(frame)
        grid.pack(fill="x")
        rows = [
            ("مزود النموذج", ttk.Combobox(grid, textvariable=self.preset,
                                           values=provider_names(), state="readonly")),
            ("رابط الاتصال", ttk.Entry(grid, textvariable=self.base_url)),
            ("اسم نموذج الرؤية", ttk.Entry(grid, textvariable=self.model)),
            ("مفتاح API (مشفر على جهازك)", ttk.Entry(grid, textvariable=self.api_key, show="•")),
            ("الهدف", ttk.Entry(grid, textvariable=self.goal)),
        ]
        for i, (label, widget) in enumerate(rows):
            ttk.Label(grid, text=label).grid(row=i, column=0, sticky="w", pady=4, padx=(0, 10))
            widget.grid(row=i, column=1, sticky="ew", pady=4)
        grid.columnconfigure(1, weight=1)
        rows[0][1].bind("<<ComboboxSelected>>", self._apply_preset)
        ttk.Label(frame, textvariable=self.privacy, wraplength=720,
                  foreground="#555").pack(anchor="w", pady=(6, 0))
        self._refresh_privacy()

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
        self.pause_button = ttk.Button(buttons, text="⏸ إيقاف مؤقت",
                                       command=self._toggle_pause, state="disabled")
        self.pause_button.pack(side="left", padx=(0, 8))
        self.stop_button = ttk.Button(buttons, text="⏹ إيقاف",
                                      command=self._stop, state="disabled")
        self.stop_button.pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="💾 حفظ الربط", command=self._save).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="🔌 اختبار الاتصال", command=self._test).pack(side="left")
        ttk.Label(buttons, text="Esc مرتين أو زاوية الشاشة: إيقاف فوري").pack(side="right")

        self.log_box = scrolledtext.ScrolledText(frame, height=16, wrap="word")
        self.log_box.pack(fill="both", expand=True)
        self._log("جاهز. جرّب أولًا وضع Mock أو الوضع التجريبي. أوامر فورية بلا نموذج: "
                  "مرر لأسفل، اكتب مرحبا، افتح notepad…")
        self.root.after(150, self._drain_log)

    # -- presets / privacy ------------------------------------------------
    def _apply_preset(self, _event=None):
        provider = by_name(self.preset.get())
        if provider:
            if provider.base_url:
                self.base_url.set(provider.base_url)
            if provider.suggested_model and not self.model.get().strip():
                self.model.set(provider.suggested_model)
            if provider.note:
                self._log(provider.note)
        self._refresh_privacy()

    def _refresh_privacy(self):
        self.privacy.set(privacy_text(by_name(self.preset.get()), self.base_url.get()))

    def _config(self) -> Config:
        return Config(base_url=self.base_url.get().strip().rstrip("/"),
                      api_key=self.api_key.get().strip(),
                      model=self.model.get().strip())

    def _save(self):
        save_config(self._config())
        self._refresh_privacy()
        messagebox.showinfo("MiralDesk", "حُفظ الربط مشفرًا على هذا الكمبيوتر فقط.")

    def _test(self):
        config = self._config()
        self._log("أختبر الاتصال بالمزود…")

        def work():
            ok, message = ping(config)
            self._log(("✓ " if ok else "✗ ") + message)

        threading.Thread(target=work, daemon=True).start()

    # -- control ----------------------------------------------------------
    def _on_escape(self, _event=None):
        if self.control.press_escape():
            self._log("⏹ أُوقف الوكيل بـEsc مرتين")

    def _stop(self):
        self.control.stop()
        self._log("⏹ طلبتَ الإيقاف")

    def _toggle_pause(self):
        paused = self.control.toggle_pause()
        self.pause_button.configure(text="▶ استئناف" if paused else "⏸ إيقاف مؤقت")
        self._log("⏸ إيقاف مؤقت" if paused else "▶ استئناف")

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

    def _marker(self, x: int, y: int):
        # Called from worker thread; draw on UI thread and let it show.
        self.root.after(0, lambda: show_marker(self.root, x, y))

    def _confirm(self, action: Action, why: str) -> bool:
        answer: queue.Queue[bool] = queue.Queue()
        sensitive = risk_reason(action) is not None
        text = f"{why}\n\n{action.type}: {action.reason}"
        if sensitive:
            self.root.after(0, lambda: answer.put(
                countdown_confirm(self.root, "موافقة لازمة — إجراء حساس", text, 10)))
        else:
            self.root.after(0, lambda: answer.put(messagebox.askyesno(
                "موافقة لازمة", text + "\n\nتنفيذ؟")))
        return answer.get()

    def _run(self):
        goal = self.goal.get().strip() or "هدف تجريبي"
        config = self._config()
        save_config(config)
        self.control = AgentControl()
        self.run_button.configure(state="disabled")
        self.pause_button.configure(state="normal", text="⏸ إيقاف مؤقت")
        self.stop_button.configure(state="normal")
        threading.Thread(target=self._worker, args=(goal, config), daemon=True).start()

    def _worker(self, goal: str, config: Config):
        try:
            if self.mock.get():
                capture, model = MockCapture(), MockModel()
            else:
                capture = ScreenCapture(config.screenshot_max_width, config.monitor)
                model = VisionModel(config)
            live = self.live.get()
            executor = RealExecutor(marker=self._marker) if live else DryRunExecutor()
            run_dir = runs_root() / datetime.now().strftime("%Y%m%d-%H%M%S")
            agent = Agent(capture, model, executor,
                          confirm_each=live, confirm=self._confirm,
                          log=self._log, run_dir=run_dir,
                          step_delay=config.step_delay, control=self.control,
                          change_wait_seconds=config.change_wait_seconds,
                          live=live)
            result = agent.run(goal)
            self._log(f"\nالنتيجة: {result.status} — {result.summary}")
            self._log(f"سجل التشغيل: {run_dir}")
        except Exception as exc:
            self._log(f"\nخطأ: {exc}")
        finally:
            def reset():
                self.run_button.configure(state="normal")
                self.pause_button.configure(state="disabled")
                self.stop_button.configure(state="disabled")
            self.root.after(0, reset)


def main() -> int:
    root = tk.Tk()
    MiralDeskApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
