from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any

ACTION_TYPES = {
    "click", "double_click", "right_click", "middle_click", "move", "drag",
    "point", "inspect", "click_element", "type", "key", "hotkey",
    "hold_key", "release_key", "hold_mouse", "release_mouse",
    "scroll", "wait", "open_app", "open_url", "open_folder", "done", "fail",
}
POINT_ACTIONS = {"click", "double_click", "right_click", "middle_click",
                 "move", "point", "inspect", "hold_mouse"}


@dataclass
class Action:
    type: str
    reason: str = ""
    x: int | None = None
    y: int | None = None
    x2: int | None = None
    y2: int | None = None
    element: int | None = None
    text: str = ""
    key: str = ""
    keys: list[str] = field(default_factory=list)
    amount: int = 0
    seconds: float = 0.0
    app: str = ""
    url: str = ""
    path: str = ""
    summary: str = ""

    def validate(self) -> "Action":
        if self.type not in ACTION_TYPES:
            raise ValueError(f"Unknown action type: {self.type!r}")
        if self.type in POINT_ACTIONS:
            if self.x is None or self.y is None:
                raise ValueError(f"{self.type} requires x and y")
            if not (0 <= self.x <= 1000 and 0 <= self.y <= 1000):
                raise ValueError("x and y must be between 0 and 1000")
        if self.type == "drag":
            if None in (self.x, self.y, self.x2, self.y2):
                raise ValueError("drag requires x, y, x2, y2")
            if not all(0 <= v <= 1000 for v in (self.x, self.y, self.x2, self.y2)):
                raise ValueError("drag coordinates must be between 0 and 1000")
        if self.type == "inspect" and (self.x2 is None) != (self.y2 is None):
            raise ValueError("inspect region needs both x2 and y2 or neither")
        if self.type == "click_element" and not (self.element and self.element > 0):
            raise ValueError("click_element requires element > 0")
        if self.type == "type" and not self.text:
            raise ValueError("type requires text")
        if self.type in {"key", "hold_key", "release_key"} and not self.key:
            raise ValueError(f"{self.type} requires key")
        if self.type == "hotkey" and not self.keys:
            raise ValueError("hotkey requires keys")
        if self.type == "wait" and not (0 <= self.seconds <= 30):
            raise ValueError("wait seconds must be between 0 and 30")
        if self.type == "open_app" and not self.app:
            raise ValueError("open_app requires app")
        if self.type == "open_url" and not self.url.startswith(("http://", "https://")):
            raise ValueError("open_url requires an http(s) url")
        if self.type == "open_folder" and not self.path:
            raise ValueError("open_folder requires path")
        return self

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v not in (None, "", [], 0, 0.0)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Action":
        if not isinstance(data, dict):
            raise ValueError("Action must be a JSON object")
        allowed = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        clean = {k: v for k, v in data.items() if k in allowed}
        for name in ("x", "y", "x2", "y2", "element"):
            if clean.get(name) is not None:
                clean[name] = int(round(float(clean[name])))
        return cls(**clean).validate()


def parse_action(raw: str) -> Action:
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
    if width <= 0 or height <= 0:
        raise ValueError("Screen size must be positive")
    px = min(width - 1, max(0, round(x / 1000 * width)))
    py = min(height - 1, max(0, round(y / 1000 * height)))
    return px, py
