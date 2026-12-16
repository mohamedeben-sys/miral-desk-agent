"""Numbered UI Automation elements (#N) on Windows.

Optional: uses the `uiautomation` package when installed on Windows;
everywhere else it quietly returns no elements, so Linux/tests never break.
Password field values are never read or exposed.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass


@dataclass
class UIElement:
    number: int
    name: str
    control_type: str
    x: int  # center, real pixels
    y: int
    is_password: bool = False

    def describe(self) -> str:
        label = self.name or "(بلا اسم)"
        return f"#{self.number} [{self.control_type}] {label}"


def format_elements(elements: list[UIElement]) -> str:
    if not elements:
        return ""
    lines = ["عناصر النافذة الأمامية المرقمة (استعمل click_element برقم العنصر):"]
    lines += [e.describe() for e in elements]
    return "\n".join(lines)


def list_foreground_elements(limit: int = 60) -> list[UIElement]:
    if not sys.platform.startswith("win"):
        return []
    try:
        import uiautomation as auto
    except ImportError:
        return []
    try:
        window = auto.GetForegroundControl()
        if window is None:
            return []
        elements: list[UIElement] = []
        for control, _depth in auto.WalkControl(window, maxDepth=6):
            if len(elements) >= limit:
                break
            try:
                rect = control.BoundingRectangle
                if rect.width() <= 0 or rect.height() <= 0:
                    continue
                is_password = bool(getattr(control, "IsPassword", False))
                name = "" if is_password else (control.Name or "")
                elements.append(UIElement(
                    number=len(elements) + 1, name=name[:80],
                    control_type=control.ControlTypeName,
                    x=int(rect.left + rect.width() / 2),
                    y=int(rect.top + rect.height() / 2),
                    is_password=is_password))
            except Exception:
                continue
        return elements
    except Exception:
        return []


def revalidate(element: UIElement) -> UIElement | None:
    """Re-read the foreground tree; return the fresh element only if the
    same number still points at the same kind/name near the same place."""
    for fresh in list_foreground_elements():
        if fresh.number != element.number:
            continue
        if fresh.control_type != element.control_type:
            return None
        if not element.is_password and fresh.name != element.name:
            return None
        if abs(fresh.x - element.x) > 40 or abs(fresh.y - element.y) > 40:
            return None
        return fresh
    return None
