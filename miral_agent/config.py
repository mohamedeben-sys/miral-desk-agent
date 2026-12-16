from __future__ import annotations

import json
import os
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

from .secrets_store import protect_secret, unprotect_secret


@dataclass
class Config:
    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    model: str = ""
    max_steps: int = 25
    screenshot_max_width: int = 1280
    step_delay: float = 0.8
    monitor: int = 1            # mss monitor index; 0 = all monitors
    change_wait_seconds: float = 5.0
    save_screenshots: bool = True
    warning: str = ""           # non-fatal load/migration warning for the UI

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            base_url=os.environ.get("MIRAL_BASE_URL", cls.base_url).rstrip("/"),
            api_key=os.environ.get("MIRAL_API_KEY", ""),
            model=os.environ.get("MIRAL_MODEL", ""),
            max_steps=int(os.environ.get("MIRAL_MAX_STEPS", "25")),
            screenshot_max_width=int(os.environ.get("MIRAL_SCREENSHOT_WIDTH", "1280")),
            step_delay=float(os.environ.get("MIRAL_STEP_DELAY", "0.8")),
            monitor=int(os.environ.get("MIRAL_MONITOR", "1")),
            save_screenshots=os.environ.get(
                "MIRAL_SAVE_SCREENSHOTS", "1") not in {"0", "false", "no"},
        )

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def validate_base_url(url: str) -> str:
    """Provider URL must be HTTPS, except a local Ollama/LM Studio server.
    Rejects credentials-in-URL and non-http(s) schemes. Returns normalized."""
    url = str(url).strip().rstrip("/")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("رابط المزود يجب أن يكون http(s) مع مضيف واضح")
    if parsed.username or parsed.password:
        raise ValueError("لا تضع اسم مستخدم/كلمة مرور داخل رابط المزود")
    if parsed.scheme == "http" and parsed.hostname.lower() not in LOCAL_HOSTS:
        raise ValueError(
            "رابط المزود يجب أن يكون HTTPS (يُسمح HTTP للمحلي فقط: "
            "localhost/127.0.0.1/::1)")
    return url


def base_url_host(url: str) -> str:
    return (urllib.parse.urlparse(str(url)).hostname or "").lower()


def _app_base() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", Path.home()))
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))


def user_config_path() -> Path:
    return _app_base() / "MiralDesk" / "settings.json"


def user_data_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", _app_base()))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "MiralDesk"


def runs_root() -> Path:
    return user_data_dir() / "runs"


def _read_saved(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_saved(path: Path, saved: dict) -> None:
    """Atomic save: temp file in the same folder, then os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    try:
        tmp.write_text(json.dumps(saved, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        if os.name != "nt":
            tmp.chmod(0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def load_saved_config(*, secret_backend=None) -> "Config":
    """Environment first, then GUI settings. Migrates a legacy plaintext
    api_key to protected storage and wipes the plaintext."""
    config = Config.from_env()
    path = user_config_path()
    saved = _read_saved(path)
    if saved.get("api_key"):
        legacy = str(saved.pop("api_key"))
        try:
            saved["api_key_protected"] = protect_secret(
                legacy, backend=secret_backend)
            _write_saved(path, saved)
        except Exception as exc:
            # Never silently keep the plaintext key on disk: scrub it even
            # if protection failed, and surface a visible warning.
            saved.pop("api_key_protected", None)
            try:
                _write_saved(path, saved)
            except Exception as scrub_exc:
                raise RuntimeError(
                    "تعذّر ترحيل مفتاح API وتعذّر مسح النص الصريح من "
                    f"{path}: {scrub_exc}") from scrub_exc
            config.warning = (
                "تعذّر تشفير مفتاح API القديم فحُذف من ملف الإعدادات "
                f"حمايةً له ({exc}). أعد إدخاله من الواجهة.")
            legacy = ""
        if legacy and not config.api_key:
            config.api_key = legacy
    if not config.api_key and saved.get("api_key_protected"):
        config.api_key = unprotect_secret(str(saved["api_key_protected"]),
                                          backend=secret_backend)
    if not config.model and saved.get("model"):
        config.model = str(saved["model"])
    if saved.get("base_url") and "MIRAL_BASE_URL" not in os.environ:
        config.base_url = str(saved["base_url"]).rstrip("/")
    return config


def save_config(config: "Config", *, secret_backend=None) -> None:
    """Key stored protected (DPAPI on Windows), never plaintext."""
    _write_saved(user_config_path(), {
        "base_url": config.base_url,
        "api_key_protected": protect_secret(config.api_key, backend=secret_backend),
        "model": config.model,
    })
