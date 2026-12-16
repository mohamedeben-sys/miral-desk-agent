from __future__ import annotations

from .actions import Action

# Words that always require a human confirmation before execution.
SENSITIVE_WORDS = (
    "delete", "remove", "erase", "format", "pay", "payment", "buy", "purchase",
    "send", "submit", "password", "login", "sign in", "install", "uninstall",
    "restart", "shutdown", "transfer", "bank",
    "حذف", "احذف", "دفع", "ادفع", "شراء", "اشتر", "إرسال", "ارسل", "أرسل",
    "كلمة المرور", "تسجيل الدخول", "تثبيت", "ثبت", "إعادة تشغيل", "إيقاف",
    "تحويل", "بنك", "supprimer", "payer", "envoyer", "installer", "redémarrer",
)
BLOCKED_KEYS = {"ctrl+alt+delete", "ctrl+alt+del"}


def risk_reason(action: Action) -> str | None:
    """Return why an action needs confirmation, or None if it is low risk."""
    haystack = " ".join(
        [action.reason, action.text, action.app, action.summary, action.key,
         action.url, action.path, "+".join(action.keys)]
    ).lower()
    if "+".join(k.lower() for k in action.keys) in BLOCKED_KEYS:
        return "اختصار نظام محظور"
    for word in SENSITIVE_WORDS:
        if word in haystack:
            return f"إجراء حساس يحتوي على: {word}"
    if action.type == "open_app":
        return "فتح برنامج"
    if action.type == "open_url":
        return "فتح رابط"
    if action.type == "open_folder":
        return "فتح مجلد"
    return None


def needs_confirmation(action: Action, confirm_each: bool) -> str | None:
    if action.type in {"done", "fail", "wait", "move", "point", "inspect",
                       "release_key", "release_mouse"}:
        return None
    reason = risk_reason(action)
    if reason:
        return reason
    if confirm_each:
        return "وضع تأكيد كل خطوة مفعّل"
    return None
