from __future__ import annotations

import base64
import io
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Screenshot:
    png_bytes: bytes
    width: int    # real screen width in pixels
    height: int   # real screen height in pixels

    @property
    def base64_png(self) -> str:
        return base64.b64encode(self.png_bytes).decode("ascii")

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.png_bytes)


class ScreenCapture:
    """Capture the primary monitor with mss and downscale with Pillow."""

    def __init__(self, max_width: int = 1280):
        self.max_width = max_width

    def capture(self) -> Screenshot:
        try:
            import mss
            from PIL import Image
        except ImportError as exc:
            raise RuntimeError(
                "Missing dependencies. Install them with: pip install -r requirements.txt"
            ) from exc
        with mss.mss() as sct:
            monitor = sct.monitors[1]  # primary monitor
            shot = sct.grab(monitor)
            image = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        width, height = image.size
        if width > self.max_width:
            ratio = self.max_width / width
            image = image.resize((self.max_width, round(height * ratio)))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return Screenshot(buffer.getvalue(), width, height)


class MockCapture:
    """A generated blank screen, for demos and tests without a display."""

    def __init__(self, width: int = 1920, height: int = 1080):
        self.width, self.height = width, height
        self.count = 0

    def capture(self) -> Screenshot:
        from PIL import Image, ImageDraw

        self.count += 1
        image = Image.new("RGB", (960, 540), (24, 28, 38))
        draw = ImageDraw.Draw(image)
        draw.rectangle([360, 230, 600, 310], fill=(52, 120, 246))
        draw.text((430, 262), "MiralDesk demo", fill=(255, 255, 255))
        draw.text((20, 20), f"step {self.count}", fill=(180, 190, 210))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return Screenshot(buffer.getvalue(), self.width, self.height)
