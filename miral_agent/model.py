from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from .actions import Action, parse_action
from .capture import Screenshot
from .config import Config, validate_base_url
from .secrets_store import redact

SYSTEM_PROMPT = """You are MiralDesk, a careful computer-using agent.
You see one screenshot and must choose exactly ONE next action toward the goal.
Reply with a single JSON object only, no prose, using this schema:
{"type":"click|double_click|right_click|middle_click|move|drag|point|inspect|click_element|type|key|hotkey|hold_key|release_key|hold_mouse|release_mouse|scroll|wait|open_app|open_url|open_folder|done|fail",
 "reason":"short reason in Arabic",
 "x":0,"y":0,            // 0..1000 relative coordinates
 "x2":0,"y2":0,          // drag end, or inspect region corner
 "element":3,            // for click_element: numbered UI element #N
 "text":"text to type",  // for type
 "key":"enter",          // for key/hold_key/release_key
 "keys":["ctrl","l"],    // for hotkey
 "amount":-5,            // for scroll, negative = down
 "seconds":1,            // for wait
 "app":"notepad",        // for open_app
 "url":"https://...",    // for open_url
 "path":"C:/Users",      // for open_folder
 "summary":"result"}     // for done/fail
Rules: prefer click_element with a listed #N element when one matches the
target; otherwise aim at the center of the target. Use inspect to zoom a
small region before clicking something tiny. Use point to indicate without
clicking. Never type passwords. Confirmation is requested automatically
before sending, deleting, paying, installing, or changing account settings.
Use done only when the screenshot proves the goal is complete; use fail when
it cannot be completed safely."""


MAX_RESPONSE_BYTES = 1_000_000


def _read_json(response, api_key: str = "") -> dict:
    raw = response.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise RuntimeError("رد المزود أكبر من الحد المسموح (1MB)")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise RuntimeError("رد المزود ليس JSON صالحًا: "
                           + redact(str(exc), api_key)) from exc
    if not isinstance(data, dict):
        raise RuntimeError("رد المزود ليس كائن JSON")
    return data


def _headers(config: Config) -> dict:
    return {"Content-Type": "application/json",
            **({"Authorization": f"Bearer {config.api_key}"} if config.api_key else {})}


def ping(config: Config, timeout: float = 15.0) -> tuple[bool, str]:
    """Connection test: GET /models. Returns (ok, Arabic message)."""
    try:
        base_url = validate_base_url(config.base_url)
    except ValueError as exc:
        return False, str(exc)
    request = urllib.request.Request(f"{base_url}/models",
                                     headers=_headers(config), method="GET")
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = _read_json(response, config.api_key)
        ms = round((time.perf_counter() - started) * 1000)
        entries = data.get("data")
        if not isinstance(entries, list) or any(
                not isinstance(m, dict) for m in entries):
            return False, "رد المزود غير متوقع: قائمة نماذج غير صالحة"
        models = [str(m.get("id", "")) for m in entries][:5]
        found = config.model in [m.get("id") for m in entries]
        note = "النموذج المختار موجود" if found else "تنبيه: النموذج المختار غير ظاهر في القائمة"
        return True, f"الاتصال ناجح ({ms}ms). {note}. نماذج متاحة: {', '.join(models) or '—'}"
    except Exception as exc:
        return False, "فشل الاتصال: " + redact(str(exc), config.api_key)


class VisionModel:
    """OpenAI-compatible chat-completions vision endpoint (stdlib HTTP)."""

    def __init__(self, config: Config):
        validate_base_url(config.base_url)  # HTTPS except local; raises
        if not config.model:
            raise RuntimeError(
                "Set MIRAL_MODEL to a vision model name, for example a "
                "multimodal model from your provider or a local Ollama vision model."
            )
        self.config = config

    def next_action(self, goal: str, shot: Screenshot, history: list[str],
                    elements_text: str = "") -> Action:
        history_text = "\n".join(history[-8:]) or "(none yet)"
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(shot.captured_at))
        text = (f"Goal: {goal}\nScreenshot time: {stamp}\n"
                f"Previous steps:\n{history_text}\n")
        if elements_text:
            text += elements_text + "\n"
        text += "Choose the single next action as JSON."
        payload = {
            "model": self.config.model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": [
                    {"type": "text", "text": text},
                    {"type": "image_url", "image_url": {"url": shot.image_data_url}},
                ]},
            ],
        }
        request = urllib.request.Request(
            f"{self.config.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers=_headers(self.config), method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                data = _read_json(response, self.config.api_key)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:500]
            raise RuntimeError("Model request failed: " +
                               redact(f"HTTP {exc.code} {body}", self.config.api_key)) from exc
        except urllib.error.URLError as exc:
            raise RuntimeError("Model request failed: " +
                               redact(str(exc), self.config.api_key)) from exc
        try:
            choices = data["choices"]
            content = choices[0]["message"]["content"]
            if not isinstance(choices, list) or not choices \
                    or not isinstance(content, str):
                raise TypeError("choices/message/content غير صالحة")
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("رد المزود غير متوقع البنية: "
                               + redact(str(exc), self.config.api_key)) from exc
        try:
            return parse_action(content)
        except ValueError as exc:
            raise RuntimeError("إجراء النموذج غير صالح: "
                               + redact(str(exc), self.config.api_key)) from exc


class MockModel:
    """Scripted model for demos and tests: click, type, then done."""

    def __init__(self):
        self._script = [
            Action(type="click", x=500, y=500, reason="نقر زر البدء في الشاشة التجريبية"),
            Action(type="type", text="مرحبا من MiralDesk", reason="كتابة نص تجريبي"),
            Action(type="done", summary="اكتملت الحلقة التجريبية بنجاح"),
        ]
        self._index = 0

    def next_action(self, goal: str, shot: Screenshot, history: list[str],
                    elements_text: str = "") -> Action:
        action = self._script[min(self._index, len(self._script) - 1)]
        self._index += 1
        return action
