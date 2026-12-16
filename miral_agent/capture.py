from __future__ import annotations

import base64
import hashlib
import io
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path


def enable_dpi_awareness() -> None:
    """Windows: make capture/execute coordinates agree under display scaling."""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor v1
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def frame_fingerprint(image) -> str:
    """Cheap fingerprint: tiny grayscale thumbnail hash."""
    thumb = image.convert("L").resize((32, 18))
    return hashlib.sha1(thumb.tobytes()).hexdigest()


@dataclass
class Screenshot:
    png_bytes: bytes
    width: int
    height: int
    jpeg_bytes: bytes = b""
    fingerprint: str = ""
    captured_at: float = field(default_factory=time.time)
    left: int = 0
    top: int = 0

    @property
    def base64_png(self) -> str:
        return base64.b64encode(self.png_bytes).decode("ascii")

    @property
    def image_data_url(self) -> str:
        if self.jpeg_bytes:
            return "data:image/jpeg;base64," + base64.b64encode(self.jpeg_bytes).decode("ascii")
        return f"data:image/png;base64,{self.base64_png}"

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.png_bytes)


def _encode(image, width: int, height: int, left: int = 0, top: int = 0) -> Screenshot:
    png = io.BytesIO()
    image.save(png, format="PNG")
    jpg = io.BytesIO()
    image.convert("RGB").save(jpg, format="JPEG", quality=80)
    return Screenshot(png.getvalue(), width, height, jpg.getvalue(),
                      frame_fingerprint(image), time.time(), left, top)


class ScreenCapture:
    """Capture a monitor (0 = all monitors) with mss, downscale, JPEG+PNG."""

    def __init__(self, max_width: int = 1280, monitor: int = 1):
        self.max_width = max_width
        self.monitor = monitor
        enable_dpi_awareness()

    def capture(self) -> Screenshot:
        try:
            import mss
            from PIL import Image
        except ImportError as exc:
            raise RuntimeError(
                "Missing dependencies. Install them with: pip install -r requirements.txt"
            ) from exc
        with mss.mss() as sct:
            index = self.monitor if 0 <= self.monitor < len(sct.monitors) else 1
            monitor = sct.monitors[index]
            shot = sct.grab(monitor)
            image = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            left, top = int(monitor.get("left", 0)), int(monitor.get("top", 0))
        width, height = image.size
        if width > self.max_width:
            ratio = self.max_width / width
            image = image.resize((self.max_width, round(height * ratio)))
        return _encode(image, width, height, left, top)

    def capture_region(self, x: int, y: int, x2: int, y2: int) -> Screenshot:
        """Zoomed crop for inspect: normalized 0..1000 region, enlarged."""
        shot = self.capture()
        from PIL import Image
        image = Image.open(io.BytesIO(shot.png_bytes))
        w, h = image.size
        box = (int(min(x, x2) / 1000 * w), int(min(y, y2) / 1000 * h),
               int(max(x, x2) / 1000 * w), int(max(y, y2) / 1000 * h))
        crop = image.crop(box)
        if crop.width and crop.width < 800:
            scale = min(4, max(1, 800 // crop.width))
            crop = crop.resize((crop.width * scale, crop.height * scale))
        return _encode(crop, shot.width, shot.height, shot.left, shot.top)


class MockCapture:
    """Generated screen for demos/tests. Each capture differs (step counter),
    so change detection sees a changed frame, like a real UI would."""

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
        draw.rectangle([20, 500, 20 + self.count * 30, 520], fill=(47, 191, 113))
        return _encode(image, self.width, self.height)
