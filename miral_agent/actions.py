from __future__ import annotations

import json
import math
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
        # Strict field types/ranges: model output is untrusted input.
        if not isinstance(self.type, str) or self.type not in ACTION_TYPES:
            raise ValueError(f"Unknown action type: {self.type!r}")
        for name, limit in (("reason", 500), ("text", 2000), ("key", 32),
                            ("app", 100), ("url", 2048), ("path", 1024),
                            ("summary", 1000)):
            value = getattr(self, name)
            if not isinstance(value, str):
                raise ValueError(f"{name} must be a string")
            if len(value) > limit:
                raise ValueError(f"{name} is too long (max {limit} chars)")
        for name in ("x", "y", "x2", "y2"):
            value = getattr(self, name)
            if value is not None:
                if isinstance(value, bool) or not isinstance(value, (int, float)) \
                        or not math.isfinite(value) or int(value) != value:
                    raise ValueError(f"{name} must be an integer")
                if not 0 <= value <= 1000:
                    raise ValueError(f"{name} must be between 0 and 1000")
                setattr(self, name, int(value))
        if self.element is not None:
            if isinstance(self.element, bool) or not isinstance(self.element, int) \
                    or not 1 <= self.element <= 10000:
                raise ValueError("element must be a positive integer")
        if isinstance(self.amount, bool) or not isinstance(self.amount, int) \
                or not -100 <= self.amount <= 100:
            raise ValueError("amount must be an integer between -100 and 100")
        if isinstance(self.seconds, bool) \
                or not isinstance(self.seconds, (int, float)) \
                or not math.isfinite(self.seconds) \
                or not 0 <= self.seconds <= 30:
            raise ValueError("wait seconds must be between 0 and 30")
        if not isinstance(self.keys, list) or len(self.keys) > 5 or any(
                not isinstance(k, str) or not k or len(k) > 32
                or not re.fullmatch(r"[A-Za-z0-9_+\- ]+", k) for k in self.keys):
            raise ValueError("keys must be a list of up to 5 key names")
        if self.key and not re.fullmatch(r"[A-Za-z0-9_+\- ]+", self.key):
            raise ValueError("key must be a key name")
        if self.type in POINT_ACTIONS and (self.x is None or self.y is None):
            raise ValueError(f"{self.type} requires x and y")
        if self.type == "drag" and None in (self.x, self.y, self.x2, self.y2):
            raise ValueError("drag requires x, y, x2, y2")
        if self.type == "inspect":
            if (self.x2 is None) != (self.y2 is None):
                raise ValueError("inspect region needs both x2 and y2 or neither")
            if self.x2 is not None:
                # Expand a zero/tiny region to a usable minimum (100x100).
                if abs(self.x2 - self.x) < 100:
                    mid = (self.x + self.x2) // 2
                    self.x, self.x2 = max(0, mid - 50), min(1000, mid + 50)
                if abs(self.y2 - self.y) < 100:
                    mid = (self.y + self.y2) // 2
                    self.y, self.y2 = max(0, mid - 50), min(1000, mid + 50)
        if self.type == "click_element" and not self.element:
            raise ValueError("click_element requires element > 0")
        if self.type == "type" and not self.text:
            raise ValueError("type requires text")
        if self.type in {"key", "hold_key", "release_key"} and not self.key:
            raise ValueError(f"{self.type} requires key")
        if self.type == "hotkey" and not self.keys:
            raise ValueError("hotkey requires keys")
        if self.type == "open_app" and not self.app.strip():
            raise ValueError("open_app requires app")
        if self.type == "open_url" and not self.url.startswith(("http://", "https://")):
            raise ValueError("open_url requires an http(s) url")
        if self.type == "open_folder" and not self.path.strip():
            raise ValueError("open_folder requires path")
        return self

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v not in (None, "", [], 0, 0.0)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Action":
        if not isinstance(data, dict):
            raise ValueError("Action must be a JSON object")
        allowed = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        unknown = set(data) - allowed
        if unknown:
            raise ValueError(f"Unknown action fields: {sorted(unknown)}")
        clean = dict(data)
        for name in ("x", "y", "x2", "y2", "element", "amount"):
            value = clean.get(name)
            if value is not None:
                if isinstance(value, bool) or not isinstance(value, (int, float)) \
                        or not math.isfinite(value) or int(value) != value:
                    raise ValueError(f"{name} must be an integer")
                clean[name] = int(value)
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
    def _reject_constant(value):
        raise ValueError(f'Invalid numeric constant in model reply: {value}')
    try:
        data = json.loads(text, parse_constant=_reject_constant)
    except ValueError as exc:
        raise ValueError(f'Invalid action JSON: {exc}') from exc
    return Action.from_dict(data)


def to_pixels(x: int, y: int, width: int, height: int,
              left: int = 0, top: int = 0) -> tuple[int, int]:
    """Normalized 0..1000 point inside a captured region -> absolute pixels.

    ``width``/``height`` are the captured region's real size and
    ``left``/``top`` its origin in the virtual desktop, so clicks land
    correctly on a second monitor or with --monitor 0 (all monitors),
    including monitors left of / above the primary (negative origin).
    """
    if width <= 0 or height <= 0:
        raise ValueError("Screen size must be positive")
    px = left + min(width - 1, max(0, round(x / 1000 * width)))
    py = top + min(height - 1, max(0, round(y / 1000 * height)))
    return px, py
