from __future__ import annotations

import json
import urllib.error
import urllib.request

from .actions import Action, parse_action
from .capture import Screenshot
from .config import Config

SYSTEM_PROMPT = """You are MiralDesk, a careful computer-using agent.
You see one screenshot and must choose exactly ONE next action toward the goal.
Reply with a single JSON object only, no prose, using this schema:
{"type":"click|double_click|right_click|move|type|key|hotkey|scroll|wait|open_app|done|fail",
 "reason":"short reason in Arabic",
 "x":0,"y":0,            // 0..1000 relative coordinates, for point actions
 "text":"text to type",  // for type
 "key":"enter",          // for key
 "keys":["ctrl","l"],    // for hotkey
 "amount":-5,            // for scroll, negative = down
 "seconds":1,            // for wait
 "app":"notepad",        // for open_app
 "summary":"result"}     // for done/fail
Rules: aim at the center of the target element. Never type passwords.
Ask for confirmation through your reason before sending, deleting, paying,
installing, or changing account settings. Use done only when the screenshot
proves the goal is complete; use fail when it cannot be completed safely."""


class VisionModel:
    """OpenAI-compatible chat-completions vision endpoint (stdlib HTTP)."""

    def __init__(self, config: Config):
        if not config.model:
            raise RuntimeError(
                "Set MIRAL_MODEL to a vision model name, for example a "
                "multimodal model from your provider or a local Ollama vision model."
            )
        self.config = config

    def next_action(self, goal: str, shot: Screenshot, history: list[str]) -> Action:
        history_text = "\n".join(history[-8:]) or "(none yet)"
        payload = {
            "model": self.config.model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": [
                    {"type": "text", "text":
                        f"Goal: {goal}\nPrevious steps:\n{history_text}\n"
                        "Choose the single next action as JSON."},
                    {"type": "image_url", "image_url": {
                        "url": f"data:image/png;base64,{shot.base64_png}"}},
                ]},
            ],
        }
        request = urllib.request.Request(
            f"{self.config.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                **({"Authorization": f"Bearer {self.config.api_key}"}
                   if self.config.api_key else {}),
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Model request failed: {exc}") from exc
        content = data["choices"][0]["message"]["content"]
        return parse_action(content)


class MockModel:
    """Scripted model for demos and tests: click, type, then done."""

    def __init__(self):
        self._script = [
            Action(type="click", x=500, y=500, reason="نقر زر البدء في الشاشة التجريبية"),
            Action(type="type", text="مرحبا من MiralDesk", reason="كتابة نص تجريبي"),
            Action(type="done", summary="اكتملت الحلقة التجريبية بنجاح"),
        ]
        self._index = 0

    def next_action(self, goal: str, shot: Screenshot, history: list[str]) -> Action:
        action = self._script[min(self._index, len(self._script) - 1)]
        self._index += 1
        return action
