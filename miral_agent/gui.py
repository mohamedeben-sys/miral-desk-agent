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
from .config import (Config, base_url_host, load_saved_config,
                     runs_root, save_config, validate_base_url)
from .control import AgentControl
from .executor import DryRunExecutor, RealExecutor
from .model import MockModel, VisionModel, ping
from .overlay import countdown_confirm, show_marker
from .providers import by_name, privacy_text, provider_names
from .safety import risk_reason
from .secrets_store import redact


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
        self.save_shots = tk.BooleanVar(value=config.save_screenshots)
        self._saved_host = base_url_host(config.base_url)
        self.privacy = tk.StringVar()

        grid = ttk.Frame(frame)
        grid.pack(fill="x")
        rows = [
            ("مزود النموذج", ttk.Combobox(grid, textvariable=self.preset,
                                           values=provider_names(), state="readonly")),
            ("رابط الاتصال", ttk.Entry(grid, textvariable=self.base_url)),
            ("اسم نموذج الرؤية", ttk.Entry(grid, textvariable=self.model)),
            ("مفتاح API (مشفر بـDPAPI على ويندوز)", ttk.Entry(grid, textvariable=self.api_key, show="•")),
            ("الهدف", ttk.Entry(grid, textvariable=self.goal)),
        ]
        for i, (label, widget) in enumerate(rows):
            ttk.Label(grid, text=label).grid(row=i, column=0, sticky="w", pady=4, padx=(0, 10))
            widget.grid(row=i, column=1, sticky="ew", pady=4)
        grid.columnconfigure(1, weight=1)
        rows[0][1].bind("<<ComboboxSelected>>", self._apply_preset)
        # Privacy text follows the actual URL field as it is edited.
        self.base_url.trace_add("write", lambda *_: self._refresh_privacy())
        ttk.Label(frame, textvariable=self.privacy, wraplength=720,
                  foreground="#555").pack(anchor="w", pady=(6, 0))
        self._refresh_privacy()

        options = ttk.Frame(frame)
        options.pack(fill="x", pady=10)
        ttk.Checkbutton(options, text="تنفيذ حقيقي للماوس ولوحة المفاتيح",
                        variable=self.live).pack(side="left", padx=(0, 16))
        ttk.Checkbutton(options, text="تجربة دون نموذج (Mock)",
                        variable=self.mock).pack(side="left", padx=(0, 16))
        ttk.Checkbutton(options, text="حفظ لقطات التشغيل (آخر 10)",
                        variable=self.save_shots).pack(side="left")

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
        ttk.Label(buttons, text="Esc مرتين (أي نافذة على ويندوز) أو زاوية الشاشة: إيقاف فوري").pack(side="right")

        self.log_box = scrolledtext.ScrolledText(frame, height=16, wrap="word")
        self.log_box.pack(fill="both", expand=True)
        self._log("جاهز. جرّب أولًا وضع Mock أو الوضع التجريبي. أوامر فورية بلا نموذج: "
                  "مرر لأسفل، اكتب مرحبا، افتح المفكرة…")
        if config.warning:
            self._log("⚠️ " + config.warning)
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
        # UI thread only: reads Tk variables.
        return Config(base_url=self.base_url.get().strip().rstrip("/"),
                      api_key=self.api_key.get().strip(),
                      model=self.model.get().strip(),
                      save_screenshots=self.save_shots.get())

    def _checked_config(self) -> Config | None:
        """Validate URL + warn on host change. UI thread only."""
        config = self._config()
        try:
            config.base_url = validate_base_url(config.base_url)
        except ValueError as exc:
            messagebox.showerror("MiralDesk", str(exc))
            return None
        host = base_url_host(config.base_url)
        if self._saved_host and host != self._saved_host:
            if not messagebox.askyesno(
                    "تغيّر مضيف المزود", default="no",
                    message=f"تغيّر مضيف المزود من {self._saved_host} إلى {host}.\n"
                            "لقطات الشاشة ومفتاح API سيُرسلان إلى المضيف "
                            "الجديد. متابعة؟"):
                return None
        return config

    def _save(self):
        config = self._checked_config()
        if config is None:
            return
        try:
            save_config(config)
        except Exception as exc:
            messagebox.showerror("MiralDesk", redact(str(exc), config.api_key))
            return
        self._saved_host = base_url_host(config.base_url)
        self._refresh_privacy()
        messagebox.showinfo("MiralDesk",
                            "حُفظ الربط على هذا الكمبيوتر فقط "
                            "(المفتاح مشفر بـDPAPI على ويندوز).")

    def _test(self):
        config = self._checked_config()
        if config is None:
            return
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
        sensitive = risk_reason(action) is not None or "حساس" in why \
            or "خطر" in why or "محظور" in why
        text = why   # reason + summary from actual fields (agent-built)
        def ask():
            try:
                if sensitive:
                    answer.put(countdown_confirm(
                        self.root, "موافقة لازمة — إجراء حساس", text, 10))
                else:
                    answer.put(messagebox.askyesno(
                        "موافقة لازمة", text + "\n\nتنفيذ؟", default="no"))
            except Exception:
                answer.put(False)   # dialog failure = refuse, never hang
        self.root.after(0, ask)
        return answer.get()

    def _run(self):
        # Read every Tk value here, on the UI thread, then hand plain
        # values to the worker thread.
        goal = self.goal.get().strip() or "هدف تجريبي"
        config = self._checked_config()
        if config is None:
            return
        live, mock = self.live.get(), self.mock.get()
        try:
            save_config(config)
            self._saved_host = base_url_host(config.base_url)
        except Exception as exc:
            messagebox.showerror("MiralDesk", redact(str(exc), config.api_key))
            return
        self.control = AgentControl()
        self.run_button.configure(state="disabled")
        self.pause_button.configure(state="normal", text="⏸ إيقاف مؤقت")
        self.stop_button.configure(state="normal")
        threading.Thread(target=self._worker,
                         args=(goal, config, live, mock), daemon=True).start()

    def _worker(self, goal: str, config: Config, live: bool, mock: bool):
        try:
            if mock:
                capture, model = MockCapture(), MockModel()
            else:
                capture = ScreenCapture(config.screenshot_max_width, config.monitor)
                model = VisionModel(config)
            executor = RealExecutor(marker=self._marker) if live else DryRunExecutor()
            run_dir = runs_root() / datetime.now().strftime("%Y%m%d-%H%M%S")
            agent = Agent(capture, model, executor,
                          confirm_each=live, confirm=self._confirm,
                          log=self._log, run_dir=run_dir,
                          step_delay=config.step_delay, control=self.control,
                          change_wait_seconds=config.change_wait_seconds,
                          live=live,
                          save_screenshots=config.save_screenshots)
            result = agent.run(goal)
            self._log(f"\nالنتيجة: {result.status} — {result.summary}")
            self._log(f"سجل التشغيل: {run_dir}")
        except Exception as exc:
            self._log(f"\nخطأ: {redact(str(exc), config.api_key)}")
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
