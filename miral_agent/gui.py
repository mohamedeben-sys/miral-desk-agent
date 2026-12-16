"""Voice-first Arabic window: speak, it executes and answers aloud.

Main screen shows one job only: a big microphone, a big request box and
a start button. Connection settings live behind the gear button. Normal
actions run directly; sensitive actions still require confirmation.
"""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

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
from .voice import VoiceError, record_wav, speak, transcribe

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
GEMINI_MODEL = "gemini-3.8-flash"
BIG = ("Segoe UI", 20, "bold")
MID = ("Segoe UI", 15)


def repaired_config(config: Config) -> Config:
    """Fix the known first-run mistakes automatically."""
    url = (config.base_url or "").strip()
    model = (config.model or "").strip()
    if "aistudio.google.com" in url or model.lower() == "gemini api key" \
            or model == "gemini-2.0-flash":
        config.base_url = GEMINI_URL
        config.model = GEMINI_MODEL
    if not url:
        config.base_url = GEMINI_URL
    if not model:
        config.model = GEMINI_MODEL
    return config


class MiralDeskApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.control = AgentControl()
        self.listening = False
        self.running = False
        root.title(f"MiralDesk {__version__} — ميرال")
        root.geometry("720x820")
        root.minsize(560, 640)
        root.bind_all("<Escape>", self._on_escape)

        config = repaired_config(load_saved_config())
        self.preset = tk.StringVar(value="Google Gemini (متوافق)")
        self.base_url = tk.StringVar(value=config.base_url)
        self.model = tk.StringVar(value=config.model)
        self.api_key = tk.StringVar(value=config.api_key)
        self.goal = tk.StringVar()
        self.live = tk.BooleanVar(value=True)
        self.mock = tk.BooleanVar(value=False)
        self.voice_on = tk.BooleanVar(value=True)
        self.save_shots = tk.BooleanVar(value=config.save_screenshots)
        self._saved_host = base_url_host(config.base_url)
        self.privacy = tk.StringVar()
        self.status = tk.StringVar(value="● جاهز — اضغط الميكروفون وتكلّم")
        self.last_reply = tk.StringVar(value="")

        frame = ttk.Frame(root, padding=20)
        frame.pack(fill="both", expand=True)
        top = ttk.Frame(frame)
        top.pack(fill="x")
        ttk.Label(top, text="🤖 MiralDesk", font=("Segoe UI", 18, "bold")).pack(side="left")
        ttk.Button(top, text="⚙ الإعدادات", command=self._settings).pack(side="right")
        ttk.Checkbutton(top, text="🔊 الصوت", variable=self.voice_on).pack(side="right", padx=10)

        ttk.Label(frame, textvariable=self.status, font=BIG,
                  wraplength=640, justify="center").pack(pady=(26, 8))
        self.mic = tk.Button(frame, text="🎙", font=("Segoe UI", 54),
                             width=4, height=2, bg="#1e9e57", fg="white",
                             activebackground="#177a43", relief="raised",
                             command=self._listen)
        self.mic.pack(pady=14)
        ttk.Label(frame, text="اضغط الميكروفون وتكلّم بالعربية", font=MID).pack()

        ttk.Label(frame, text="أو اكتب طلبك هنا:", font=MID).pack(anchor="w", pady=(22, 4))
        goal_entry = ttk.Entry(frame, textvariable=self.goal, font=("Segoe UI", 18))
        goal_entry.pack(fill="x", ipady=12)
        goal_entry.bind("<Return>", lambda _e: self._run())

        self.run_button = tk.Button(frame, text="▶ ابدأ التنفيذ", font=BIG,
                                    bg="#1463c3", fg="white", height=2,
                                    command=self._run)
        self.run_button.pack(fill="x", pady=(18, 10))
        row = ttk.Frame(frame)
        row.pack(fill="x")
        self.pause_button = tk.Button(row, text="⏸ إيقاف مؤقت", font=MID,
                                      command=self._toggle_pause, state="disabled")
        self.pause_button.pack(side="left", expand=True, fill="x", padx=(0, 8), ipady=8)
        self.stop_button = tk.Button(row, text="⏹ إيقاف", font=MID, bg="#c0392b",
                                     fg="white", command=self._stop, state="disabled")
        self.stop_button.pack(side="left", expand=True, fill="x", ipady=8)

        ttk.Label(frame, textvariable=self.last_reply, font=("Segoe UI", 16),
                  wraplength=640, justify="center").pack(pady=(24, 0))
        ttk.Label(frame, text="الإيقاف الفوري: Esc مرتين أو زاوية الشاشة",
                  foreground="#666").pack(side="bottom", pady=8)
        if not config.api_key:
            self.status.set("يلزم إعداد الاتصال أولًا — اضغط ⚙ الإعدادات")
        if config.warning:
            self.last_reply.set("⚠️ " + config.warning)
        self.root.after(150, self._drain_log)

    # -- voice -------------------------------------------------------------
    def _say(self, text: str):
        self.last_reply.set(text)
        if self.voice_on.get():
            threading.Thread(target=speak, args=(text,), daemon=True).start()

    def _listen(self):
        if self.listening or self.running:
            return
        config = self._checked_config()
        if config is None:
            return
        if not config.api_key and not self.mock.get():
            self.status.set("يلزم مفتاح Gemini — اضغط ⚙ الإعدادات")
            self._settings()
            return
        self.listening = True
        self.mic.configure(bg="#c0392b", text="🔴")
        self.status.set("🎙 أستمع إليك… تكلّم الآن")

        def work():
            try:
                wav = record_wav(seconds=8)
                self.root.after(0, lambda: self.status.set("⏳ فهمت الصوت، أحوّله إلى طلب…"))
                text = transcribe(wav, config.api_key)
                def done():
                    self.goal.set(text)
                    self.status.set("✅ سمعتك — أنفّذ الآن")
                    self._say(f"حاضر، سأنفّذ: {text}")
                    self._run()
                self.root.after(0, done)
            except VoiceError as exc:
                self.root.after(0, lambda: self._voice_failed(str(exc)))
            except Exception as exc:
                self.root.after(0, lambda: self._voice_failed(redact(str(exc), config.api_key)))
            finally:
                self.listening = False
                self.root.after(0, lambda: self.mic.configure(bg="#1e9e57", text="🎙"))

        threading.Thread(target=work, daemon=True).start()

    def _voice_failed(self, message: str):
        self.status.set("⚠️ لم أستطع السماع")
        self._say(message + ". اكتب طلبك أو حاول مرة أخرى.")

    # -- settings ----------------------------------------------------------
    def _settings(self):
        win = tk.Toplevel(self.root)
        win.title("إعدادات الاتصال")
        win.geometry("620x520")
        frame = ttk.Frame(win, padding=18)
        frame.pack(fill="both", expand=True)
        grid = ttk.Frame(frame)
        grid.pack(fill="x")
        rows = [
            ("المزود", ttk.Combobox(grid, textvariable=self.preset,
                                    values=provider_names(), state="readonly")),
            ("رابط الاتصال", ttk.Entry(grid, textvariable=self.base_url)),
            ("اسم النموذج", ttk.Entry(grid, textvariable=self.model)),
            ("مفتاح API", ttk.Entry(grid, textvariable=self.api_key, show="•")),
        ]
        for i, (label, widget) in enumerate(rows):
            ttk.Label(grid, text=label, font=MID).grid(row=i, column=0, sticky="w", pady=8, padx=(0, 10))
            widget.grid(row=i, column=1, sticky="ew", pady=8, ipady=6)
        grid.columnconfigure(1, weight=1)
        rows[0][1].bind("<<ComboboxSelected>>", self._apply_preset)
        self.base_url.trace_add("write", lambda *_: self._refresh_privacy())
        self._refresh_privacy()
        ttk.Label(frame, textvariable=self.privacy, wraplength=560,
                  foreground="#555").pack(anchor="w", pady=10)
        ttk.Checkbutton(frame, text="تنفيذ حقيقي للماوس ولوحة المفاتيح",
                        variable=self.live).pack(anchor="w", pady=4)
        ttk.Checkbutton(frame, text="تجربة دون نموذج (Mock)",
                        variable=self.mock).pack(anchor="w", pady=4)
        ttk.Checkbutton(frame, text="حفظ لقطات التشغيل (آخر 10)",
                        variable=self.save_shots).pack(anchor="w", pady=4)
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=16)
        ttk.Button(buttons, text="💾 حفظ الربط", command=self._save).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="🔌 اختبار الاتصال", command=self._test).pack(side="left")

    def _apply_preset(self, _event=None):
        provider = by_name(self.preset.get())
        if provider:
            if provider.base_url:
                self.base_url.set(provider.base_url)
            if provider.suggested_model:
                self.model.set(provider.suggested_model)
        self._refresh_privacy()

    def _refresh_privacy(self):
        self.privacy.set(privacy_text(by_name(self.preset.get()), self.base_url.get()))

    def _config(self) -> Config:
        return Config(base_url=self.base_url.get().strip().rstrip("/"),
                      api_key=self.api_key.get().strip(),
                      model=self.model.get().strip(),
                      save_screenshots=self.save_shots.get())

    def _checked_config(self) -> Config | None:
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
                            "لقطات الشاشة ومفتاح API سيُرسلان إلى المضيف الجديد. متابعة؟"):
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
        self.status.set("● جاهز — اضغط الميكروفون وتكلّم")
        messagebox.showinfo("MiralDesk", "حُفظ الربط على هذا الكمبيوتر فقط.")

    def _test(self):
        config = self._checked_config()
        if config is None:
            return
        self.status.set("⏳ أختبر الاتصال…")
        def work():
            ok, message = ping(config)
            self.root.after(0, lambda: self._say(("✓ " if ok else "✗ ") + message))
            self.root.after(0, lambda: self.status.set("● جاهز — اضغط الميكروفون وتكلّم"))
        threading.Thread(target=work, daemon=True).start()

    # -- control -----------------------------------------------------------
    def _on_escape(self, _event=None):
        if self.control.press_escape():
            self.status.set("⏹ توقفت")
            self._say("توقفت.")

    def _stop(self):
        self.control.stop()
        self.status.set("⏹ طلبتَ الإيقاف")

    def _toggle_pause(self):
        paused = self.control.toggle_pause()
        self.pause_button.configure(text="▶ استئناف" if paused else "⏸ إيقاف مؤقت")
        self.status.set("⏸ إيقاف مؤقت" if paused else "⏳ أعمل…")

    def _log(self, text: str):
        self.log_queue.put(text)

    def _drain_log(self):
        latest = None
        while True:
            try:
                latest = self.log_queue.get_nowait()
            except queue.Empty:
                break
        if latest and self.running:
            short = " ".join(latest.split())[:140]
            if short:
                self.last_reply.set(short)
        self.root.after(300, self._drain_log)

    def _marker(self, x: int, y: int):
        self.root.after(0, lambda: show_marker(self.root, x, y))

    def _confirm(self, action: Action, why: str) -> bool:
        answer: queue.Queue[bool] = queue.Queue()
        sensitive = risk_reason(action) is not None or "حساس" in why \
            or "خطر" in why or "محظور" in why
        def ask():
            try:
                if sensitive:
                    answer.put(countdown_confirm(
                        self.root, "موافقة لازمة — إجراء حساس", why, 10))
                else:
                    answer.put(messagebox.askyesno(
                        "موافقة لازمة", why + "\n\nتنفيذ؟", default="no"))
            except Exception:
                answer.put(False)
        self.root.after(0, ask)
        return answer.get()

    def _run(self):
        if self.running:
            return
        goal = self.goal.get().strip()
        if not goal:
            self.status.set("اكتب طلبك أو اضغط الميكروفون وتكلّم")
            return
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
        self.running = True
        self.status.set("⏳ أعمل… أرى الشاشة وأتكيّف معها")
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
                          confirm_each=False, confirm=self._confirm,
                          log=self._log, run_dir=run_dir,
                          step_delay=config.step_delay, control=self.control,
                          change_wait_seconds=config.change_wait_seconds,
                          live=live,
                          save_screenshots=config.save_screenshots)
            result = agent.run(goal)
            done = result.status == "done"
            message = ("✅ انتهيت. " if done else "⚠️ توقفت. ") + result.summary
            self.root.after(0, lambda: self.status.set(
                "✅ انتهيت — اضغط الميكروفون لطلب جديد" if done else "⚠️ توقفت"))
            self.root.after(0, lambda: self._say(message))
        except Exception as exc:
            message = redact(str(exc), config.api_key)
            self.root.after(0, lambda: self.status.set("⚠️ حدث خطأ"))
            self.root.after(0, lambda: self._say("حدث خطأ: " + message[:200]))
        finally:
            def reset():
                self.running = False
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
