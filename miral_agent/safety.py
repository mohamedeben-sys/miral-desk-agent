from __future__ import annotations

import re
from pathlib import Path

from .actions import Action
from .instant import ALLOWED_APPS, resolve_app_name
from .secrets_store import redact

# Words that require a human confirmation when they appear in the action
# description or in the UIA target's name. This is keyword detection, not
# a guarantee: in --auto mode a sensitive click whose label/reason carries
# none of these words may still run, which the docs state honestly.
SENSITIVE_WORDS = (
    "delete", "remove", "erase", "format", "pay", "payment", "buy", "purchase",
    "checkout", "place order", "confirm payment", "send", "submit", "password",
    "login", "sign in", "install", "uninstall", "restart", "shutdown",
    "transfer", "bank",
    "حذف", "احذف", "دفع", "ادفع", "شراء", "اشتر", "إتمام الشراء", "تأكيد الدفع",
    "إرسال", "ارسل", "أرسل", "كلمة المرور", "تسجيل الدخول", "تثبيت", "ثبت",
    "إعادة تشغيل", "إيقاف", "تحويل", "بنك",
    "supprimer", "payer", "envoyer", "installer", "redémarrer",
)
BLOCKED_KEYS = {"ctrl+alt+delete", "ctrl+alt+del"}
CLICK_TYPES = {"click", "double_click", "right_click", "middle_click",
               "click_element", "drag", "hold_mouse"}
# Keys that close/delete/submit; dangerous alone or in any hotkey order.
DANGEROUS_KEYS = {"delete", "del", "backspace", "enter", "return", "esc",
                  "escape"}
SCRIPT_EXTS = {".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".jse",
               ".wsf", ".wsh", ".msi", ".com", ".scr", ".lnk", ".url",
               ".hta", ".reg", ".jar", ".sh"}


def _norm_keys(keys) -> list[str]:
    return [str(k).strip().lower() for k in keys]


def dangerous_key_reason(action: Action) -> str | None:
    keys = _norm_keys(action.keys)
    keyset = set(keys)
    if "+".join(keys) in BLOCKED_KEYS or {"ctrl", "alt"} <= keyset and \
            keyset & {"delete", "del"}:
        return "اختصار نظام محظور"
    if "alt" in keyset and "f4" in keyset:
        return "اختصار إغلاق خطر: Alt+F4"
    if keyset & {"ctrl", "cmd", "command", "win"} and keyset & {"w", "q"}:
        return "اختصار إغلاق خطر: Ctrl+W/Q"
    if keyset & DANGEROUS_KEYS:
        return f"مفتاح حذف/إغلاق/إرسال خطر: {sorted(keyset & DANGEROUS_KEYS)[0]}"
    if action.type in {"key", "hold_key"} and \
            action.key.strip().lower() in DANGEROUS_KEYS | {"alt", "f4"}:
        return f"مفتاح حذف/إغلاق/إرسال خطر: {action.key}"
    return None


def risk_reason(action: Action, element_name: str = "") -> str | None:
    """Why an action needs confirmation, from its type, keys, UIA target
    name and description — not from the model's reason alone."""
    danger = dangerous_key_reason(action)
    if danger:
        return danger
    if action.type == "type" and ("\n" in action.text or "\r" in action.text):
        return "كتابة تنتهي/تحتوي سطرًا جديدًا قد تُرسل النص"
    haystack = " ".join(
        [action.reason, action.text, action.app, action.summary, action.key,
         action.url, action.path, "+".join(action.keys), element_name]
    ).lower()
    for word in SENSITIVE_WORDS:
        if word in haystack:
            return f"إجراء حساس يحتوي على: {word}"
    if action.type == "open_app":
        return f"تشغيل برنامج: {resolve_app_name(action.app)}"
    if action.type == "open_url":
        return "فتح رابط"
    if action.type == "open_folder":
        return "فتح مجلد"
    return None


def needs_confirmation(action: Action, confirm_each: bool,
                       element_name: str = "", live: bool = False) -> str | None:
    if action.type in {"done", "fail", "wait", "move", "point", "inspect",
                       "release_key", "release_mouse"}:
        return None
    reason = risk_reason(action, element_name)
    if reason:
        return reason
    if live and action.type in CLICK_TYPES:
        # --auto never bypasses click confirmation in live mode.
        return "نقر حقيقي بالماوس"
    if confirm_each:
        return "وضع تأكيد كل خطوة مفعّل"
    return None


def validate_open_target(action: Action) -> None:
    """Refuse dangerous open_app/open_folder targets. Raises ValueError."""
    if action.type == "open_app":
        app = action.app.strip()
        if app.startswith(("\\\\", "//")) or "://" in app or ":" in app \
                or "/" in app or "\\" in app:
            raise ValueError(f"اسم برنامج مرفوض: {app!r}")
        resolved = resolve_app_name(app)
        name = resolved.lower()
        if name.endswith(".exe"):
            name = name[:-4]
        if Path(name).suffix in SCRIPT_EXTS or name not in ALLOWED_APPS:
            raise ValueError(
                f"برنامج غير مسموح: {app!r} (قائمة سماح بأسماء معروفة فقط)")
    elif action.type == "open_folder":
        raw = action.path.strip()
        if raw.startswith(("\\\\", "//")):
            raise ValueError("مسارات UNC مرفوضة")
        if Path(raw).suffix.lower() in SCRIPT_EXTS:
            raise ValueError("فتح ملف تنفيذي/سكربت/اختصار كمجلد مرفوض")
        folder = Path(raw).expanduser()
        if not folder.is_dir():
            raise ValueError(f"ليس مجلدًا حقيقيًا موجودًا: {raw!r}")


def action_summary(action: Action, element_name: str = "") -> str:
    """Confirmation summary built from the action's actual fields, with
    secrets masked. Shown verbatim in the confirmation dialog."""
    lines = [f"النوع: {action.type}"]
    if action.type == "click_element":
        lines.append(f"العنصر: #{action.element}"
                     + (f" — {element_name}" if element_name else ""))
    if action.x is not None and action.y is not None:
        coords = f"الإحداثيات: ({action.x}, {action.y})"
        if action.x2 is not None and action.y2 is not None:
            coords += f" ← ({action.x2}, {action.y2})"
        lines.append(coords)
    if action.type == "type":
        secretish = any(w in (action.reason + action.text).lower()
                        for w in ("password", "كلمة المرور", "token", "secret"))
        shown = "••• (مخفي)" if secretish else redact(action.text)[:120]
        lines.append(f"النص (طوله {len(action.text)}): {shown}")
    if action.keys:
        lines.append("المفاتيح: " + "+".join(action.keys))
    if action.key:
        lines.append(f"المفتاح: {action.key}")
    if action.app:
        lines.append(f"البرنامج: {resolve_app_name(action.app)}")
    if action.url:
        lines.append(f"الرابط: {action.url}")
    if action.path:
        lines.append(f"المسار: {action.path}")
    if action.amount:
        lines.append(f"مقدار التمرير: {action.amount}")
    if action.reason:
        lines.append(f"سبب النموذج: {redact(action.reason)}")
    return "\n".join(lines)


def sanitized_action_dict(action: Action) -> dict:
    """Action dict safe for logs/history: typed text becomes length only."""
    data = action.to_dict()
    if "text" in data:
        data["text"] = f"<نص طوله {len(action.text)} حرفًا>"
    if action.text and data.get("reason"):
        data["reason"] = data["reason"].replace(action.text, "<نص مخفي>")
    return data
