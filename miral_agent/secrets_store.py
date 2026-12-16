"""API-key storage: DPAPI on Windows, 0600 file elsewhere. Never plaintext
in settings.json on Windows."""
from __future__ import annotations

import base64
import ctypes
import os
import re
import sys


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = _DataBlob()
    func = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not func(ctypes.byref(blob_in), None, None, None, None, 0,
                ctypes.byref(blob_out)):
        raise OSError("DPAPI operation failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def protect_secret(secret: str, *, backend=None) -> str:
    """Return an opaque stored form. backend(protect: bool, data: bytes)->bytes
    is injectable for tests."""
    if not secret:
        return ""
    raw = secret.encode("utf-8")
    if backend is not None:
        return "test:" + base64.b64encode(backend(True, raw)).decode("ascii")
    if sys.platform.startswith("win"):
        return "dpapi:" + base64.b64encode(_dpapi(raw, True)).decode("ascii")
    # Non-Windows fallback: base64 in a 0600 settings file (not encryption;
    # documented honestly in README).
    return "b64:" + base64.b64encode(raw).decode("ascii")


def unprotect_secret(stored: str, *, backend=None) -> str:
    if not stored:
        return ""
    try:
        kind, _, payload = stored.partition(":")
        raw = base64.b64decode(payload)
        if kind == "test" and backend is not None:
            return backend(False, raw).decode("utf-8")
        if kind == "dpapi":
            return _dpapi(raw, False).decode("utf-8")
        if kind == "b64":
            return raw.decode("utf-8")
    except Exception:
        return ""
    return ""


def redact(text: str, *secrets: str) -> str:
    """Strip API keys / bearer tokens from provider error messages."""
    out = str(text)
    for secret in secrets:
        if secret:
            out = out.replace(secret, "***")
    out = re.sub(r"(?i)(authorization\s*[:=]\s*bearer\s+)[^\s\"']+", r"\1***", out)
    out = re.sub(r"\bsk-[A-Za-z0-9_\-]{8,}\b", "***", out)
    out = re.sub(r"(?i)(api[_-]?key\s*[:=]\s*)[^\s\"',}]+", r"\1***", out)
    return out
