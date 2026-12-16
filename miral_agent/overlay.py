"""On-screen marker before a click + countdown confirmation dialog.

Both run on the Tk UI thread; the agent worker calls them through the GUI's
marshal helpers. Headless/test use is safe: failures are swallowed.
"""
from __future__ import annotations


def show_marker(root, x: int, y: int, ms: int = 450) -> None:
    """Small transparent ring at (x, y) for a moment, then it disappears."""
    try:
        import tkinter as tk

        win = tk.Toplevel(root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        size = 44
        win.geometry(f"{size}x{size}+{x - size // 2}+{y - size // 2}")
        try:
            win.attributes("-transparentcolor", "magenta")
            bg = "magenta"
        except Exception:
            win.attributes("-alpha", 0.85)
            bg = "white"
        canvas = tk.Canvas(win, width=size, height=size, bg=bg,
                           highlightthickness=0)
        canvas.pack()
        canvas.create_oval(4, 4, size - 4, size - 4, outline="#ff3b30", width=4)
        canvas.create_oval(size // 2 - 3, size // 2 - 3, size // 2 + 3,
                           size // 2 + 3, fill="#ff3b30", outline="")
        win.after(ms, win.destroy)
        win.update_idletasks()
    except Exception:
        pass


def countdown_confirm(root, title: str, text: str, seconds: int = 10) -> bool:
    """Modal confirmation with a countdown. Confirmation stays mandatory:
    doing nothing cancels; only an explicit click approves."""
    import tkinter as tk
    from tkinter import ttk

    result = {"ok": False}
    win = tk.Toplevel(root)
    win.title(title)
    win.attributes("-topmost", True)
    win.grab_set()
    ttk.Label(win, text=text, padding=16, wraplength=460).pack()
    label = ttk.Label(win, text="", padding=(16, 0))
    label.pack()
    row = ttk.Frame(win, padding=16)
    row.pack()
    execute_btn = ttk.Button(row, text="تنفيذ", command=lambda: _close(True))
    execute_btn.pack(side="left", padx=6)
    cancel_btn = ttk.Button(row, text="إلغاء", command=lambda: _close(False))
    cancel_btn.pack(side="left", padx=6)

    def _close(ok: bool):
        result["ok"] = ok
        win.destroy()

    # Execute is never the default: Cancel takes focus, Enter/Escape
    # cancel, and Enter on the Execute button itself does not approve —
    # only an explicit mouse click on it does.
    cancel_btn.focus_set()
    win.bind("<Return>", lambda _e: _close(False))
    win.bind("<Escape>", lambda _e: _close(False))
    execute_btn.bind("<Return>", lambda _e: "break")
    win.protocol("WM_DELETE_WINDOW", lambda: _close(False))

    remaining = [seconds]

    def tick():
        if not win.winfo_exists():
            return
        label.configure(text=f"سيُلغى تلقائيًا بعد {remaining[0]} ثوانٍ إن لم توافق")
        if remaining[0] <= 0:
            _close(False)
            return
        remaining[0] -= 1
        win.after(1000, tick)

    tick()
    root.wait_window(win)
    return result["ok"]
