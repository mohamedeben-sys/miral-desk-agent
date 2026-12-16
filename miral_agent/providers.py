"""Vision-model provider presets (all OpenAI-compatible chat endpoints).

Anthropic note: Anthropic's own API is not OpenAI-shaped, so it is offered
honestly through OpenRouter (which serves Claude models over an
OpenAI-compatible endpoint) rather than pretending a direct preset works.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str
    suggested_model: str
    needs_key: bool
    local: bool
    note: str


PROVIDERS: list[Provider] = [
    Provider("OpenAI", "https://api.openai.com/v1", "gpt-4o-mini", True, False,
             "لقطات الشاشة تُرسل إلى OpenAI."),
    Provider("OpenRouter", "https://openrouter.ai/api/v1",
             "openai/gpt-4o-mini", True, False,
             "بوابة واحدة لنماذج كثيرة، منها Claude من Anthropic."),
    Provider("Google Gemini (متوافق)", "https://generativelanguage.googleapis.com/v1beta/openai",
             "gemini-2.0-flash", True, False,
             "نقطة Gemini المتوافقة مع OpenAI؛ اللقطات تُرسل إلى Google."),
    Provider("Anthropic Claude عبر OpenRouter", "https://openrouter.ai/api/v1",
             "anthropic/claude-sonnet-4", True, False,
             "Claude عبر بوابة OpenRouter المتوافقة؛ يلزم مفتاح OpenRouter."),
    Provider("Ollama محلي (مجاني)", "http://localhost:11434/v1",
             "llama3.2-vision", False, True,
             "محلي بالكامل: لا تغادر اللقطات جهازك."),
    Provider("LM Studio محلي", "http://localhost:1234/v1", "", False, True,
             "محلي بالكامل: لا تغادر اللقطات جهازك."),
    Provider("مخصص", "", "", True, False,
             "أي خادم متوافق مع OpenAI تختاره أنت."),
]


def provider_names() -> list[str]:
    return [p.name for p in PROVIDERS]


def by_name(name: str) -> Provider | None:
    for p in PROVIDERS:
        if p.name == name:
            return p
    return None


def privacy_text(provider: Provider | None, base_url: str) -> str:
    if provider and provider.local:
        return "الخصوصية: النموذج محلي، لقطات الشاشة لا تغادر جهازك."
    host = base_url.split("/")[2] if "://" in base_url and len(base_url.split("/")) > 2 else base_url
    return (f"الخصوصية: لقطة الشاشة والهدف يُرسلان إلى {host or 'مزود النموذج'} "
            "في كل خطوة. مفتاح API يبقى مشفرًا على جهازك ولا يُرسل إلا للمزود.")
