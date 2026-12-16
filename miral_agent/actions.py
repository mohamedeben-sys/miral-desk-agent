from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any

ACTION_TYPES = {
    "click", "double_click", "right_click", "move", "type", "key",
    "hotkey", "scroll", "wait", "open_app", "done", "fail",
}
POINT_ACTIONS = {"click", "double_click", "right_click", "move"}


@dataclass
class Action:
    type: str
    reason: str = ""
    x: int | None = None          # 0..1000, relative to screenshot width
    y: int | None = None          # 0..1000, relative to screenshot height
    text: str = ""
    key: str = ""
    keys: list[str] = field(default_factory=list)
    amount: int = 0               # scroll clicks; positive = up
    seconds: float = 0.0
    app: str = ""
    summary: str = ""

    def validate(self) -> "Action":
        if self.type not in ACTION_TYPES:
            raise ValueError(f"Unknown action type: {self.type!r}")
        if self.type in POINT_ACTIONS:
            if self.x is None or self.y is None:
                raise ValueError(f"{self.type} requires x and y")
            if not (0 <= self.x <= 1000 and 0 <= self.y <= 1000):
                raise ValueError("x and y must be between 0 and 1000")
        if self.type == "type" and not self.text:
            raise ValueError("type requires text")
        if self.type == "key" and not self.key:
            raise ValueError("key requires key")
        if self.type == "hotkey" and not self.keys:
            raise ValueError("hotkey requires keys")
        if self.type == "wait" and not (0 <= self.seconds <= 30):
            raise ValueError("wait seconds must be between 0 and 30")
        if self.type == "open_app" and not self.app:
            raise ValueError("open_app requires app")
        return self

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v not in (None, "", [], 0, 0.0)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Action":
        if not isinstance(data, dict):
            raise ValueError("Action must be a JSON object")
        allowed = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        clean = {k: v for k, v in data.items() if k in allowed}
        if "x" in clean and clean["x"] is not None:
            clean["x"] = int(round(float(clean["x"])))
        if "y" in clean and clean["y"] is not None:
            clean["y"] = int(round(float(clean["y"])))
        return cls(**clean).validate()


def parse_action(raw: str) -> Action:
    """Parse one JSON action from a model reply, tolerating code fences."""
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    else:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end < start:
            raise ValueError(f"No JSON object in model reply: {raw[:200]!r}")
        text = text[start:end + 1]
    return Action.from_dict(json.loads(text))


def to_pixels(x: int, y: int, width: int, height: int) -> tuple[int, int]:
    """Map normalized 0..1000 coordinates to real screen pixels."""
    if width <= 0 or height <= 0:
        raise ValueError("Screen size must be positive")
    px = min(width - 1, max(0, round(x / 1000 * width)))
    py = min(height - 1, max(0, round(y / 1000 * height)))
    return px, py
