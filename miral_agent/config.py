from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class Config:
    # Any OpenAI-compatible vision endpoint works, including a local Ollama
    # server at http://localhost:11434/v1 with a vision model.
    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    model: str = ""
    max_steps: int = 25
    screenshot_max_width: int = 1280
    step_delay: float = 0.8

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            base_url=os.environ.get("MIRAL_BASE_URL", cls.base_url).rstrip("/"),
            api_key=os.environ.get("MIRAL_API_KEY", ""),
            model=os.environ.get("MIRAL_MODEL", ""),
            max_steps=int(os.environ.get("MIRAL_MAX_STEPS", "25")),
            screenshot_max_width=int(os.environ.get("MIRAL_SCREENSHOT_WIDTH", "1280")),
            step_delay=float(os.environ.get("MIRAL_STEP_DELAY", "0.8")),
        )


def user_config_path():
    """Per-user settings file (Windows: %APPDATA%\\MiralDesk\\settings.json)."""
    import json  # noqa: F401  (kept local to avoid import cost at module load)
    from pathlib import Path

    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home()))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "MiralDesk" / "settings.json"


def load_saved_config() -> "Config":
    """Environment first, then settings saved from the GUI."""
    import json

    config = Config.from_env()
    path = user_config_path()
    if path.exists():
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        if not config.model and saved.get("model"):
            config.model = str(saved["model"])
        if not config.api_key and saved.get("api_key"):
            config.api_key = str(saved["api_key"])
        if saved.get("base_url") and "MIRAL_BASE_URL" not in os.environ:
            config.base_url = str(saved["base_url"]).rstrip("/")
    return config


def save_config(config: "Config") -> None:
    """Save GUI settings locally. The API key stays on this computer only."""
    import json

    path = user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {"base_url": config.base_url, "api_key": config.api_key,
             "model": config.model},
            ensure_ascii=False, indent=2,
        ),
        encoding="utf-8",
    )
    if os.name != "nt":
        path.chmod(0o600)
