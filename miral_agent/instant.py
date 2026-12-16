"""Instant commands (Arabic/English) executed without calling the model.

They still pass through the same safety gate as model actions.
Returns None when the text is not an instant command (normal goal).
"""
from __future__ import annotations

import re

from .actions import Action

_SCROLL = {
    "مرر لأسفل": -5, "مرّر لأسفل": -5, "انزل": -5, "scroll down": -5,
    "مرر لأعلى": 5, "مرّر لأعلى": 5, "اصعد": 5, "scroll up": 5,
}
_KEYS = {
    "التبويب التالي": ("hotkey", ["ctrl", "tab"]), "next tab": ("hotkey", ["ctrl", "tab"]),
    "التبويب السابق": ("hotkey", ["ctrl", "shift", "tab"]),
    "previous tab": ("hotkey", ["ctrl", "shift", "tab"]),
    "كبر": ("hotkey", ["ctrl", "+"]), "كبّر": ("hotkey", ["ctrl", "+"]),
    "zoom in": ("hotkey", ["ctrl", "+"]),
    "صغر": ("hotkey", ["ctrl", "-"]), "صغّر": ("hotkey", ["ctrl", "-"]),
    "zoom out": ("hotkey", ["ctrl", "-"]),
    "اضغط إدخال": ("key", "enter"), "press enter": ("key", "enter"),
    "اضغط هروب": ("key", "esc"), "press escape": ("key", "esc"),
    "انسخ": ("hotkey", ["ctrl", "c"]), "copy": ("hotkey", ["ctrl", "c"]),
    "الصق": ("hotkey", ["ctrl", "v"]), "paste": ("hotkey", ["ctrl", "v"]),
    "احفظ": ("hotkey", ["ctrl", "s"]), "save": ("hotkey", ["ctrl", "s"]),
    "تراجع": ("hotkey", ["ctrl", "z"]), "undo": ("hotkey", ["ctrl", "z"]),
}

# Common Arabic app names -> real Windows commands, plus the allowlist of
# program names open_app may launch (anything else is refused by safety).
APP_ALIASES = {
    "المفكرة": "notepad", "مفكرة": "notepad",
    "الحاسبة": "calc", "حاسبة": "calc",
    "الرسام": "mspaint", "رسام": "mspaint",
    "المتصفح": "msedge", "متصفح": "msedge",
    "المستكشف": "explorer", "مستكشف": "explorer",
    "مستكشف الملفات": "explorer", "الملفات": "explorer", "ملفات": "explorer",
    "calculator": "calc", "paint": "mspaint", "edge": "msedge",
    "google chrome": "chrome",
}
ALLOWED_APPS = {
    "notepad", "calc", "mspaint", "explorer", "msedge", "chrome",
    "firefox", "brave", "opera", "wordpad", "snippingtool", "magnify",
    "osk", "charmap", "wmplayer", "vlc", "telegram",
}


def resolve_app_name(app: str) -> str:
    """Arabic/common name -> Windows command; unknown names pass through
    unchanged so the safety allowlist can refuse them explicitly."""
    name = " ".join(str(app).strip().split())
    return APP_ALIASES.get(name, APP_ALIASES.get(name.lower(), name))


def parse_instant_command(text: str) -> Action | None:
    goal = " ".join(text.strip().split())
    low = goal.lower()
    if low in _SCROLL:
        return Action(type="scroll", amount=_SCROLL[low],
                      reason=f"أمر فوري: {goal}").validate()
    if low in _KEYS:
        kind, value = _KEYS[low]
        if kind == "key":
            return Action(type="key", key=value, reason=f"أمر فوري: {goal}").validate()
        return Action(type="hotkey", keys=list(value),
                      reason=f"أمر فوري: {goal}").validate()
    m = re.match(r"^(?:اكتب|type)\s+(.+)$", goal, re.I)
    if m:
        return Action(type="type", text=m.group(1),
                      reason="أمر فوري: كتابة نص").validate()
    m = re.match(r"^(?:افتح|open)\s+(https?://\S+)$", goal, re.I)
    if m:
        return Action(type="open_url", url=m.group(1),
                      reason="أمر فوري: فتح رابط").validate()
    m = re.match(r"^(?:افتح مجلد|open folder)\s+(.+)$", goal, re.I)
    if m:
        return Action(type="open_folder", path=m.group(1),
                      reason="أمر فوري: فتح مجلد").validate()
    m = re.match(r"^(?:افتح|open)\s+(\S[\w .\-]*)$", goal, re.I)
    if m and len(goal.split()) <= 4:
        return Action(type="open_app", app=resolve_app_name(m.group(1)),
                      reason="أمر فوري: فتح برنامج").validate()
    m = re.match(r"^(?:اضغط|press)\s+([a-z0-9]+)$", goal, re.I)
    if m:
        return Action(type="key", key=m.group(1).lower(),
                      reason="أمر فوري: ضغط مفتاح").validate()
    return None
