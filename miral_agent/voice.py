"""Voice in/out for MiralDesk: push-to-talk Arabic + spoken replies.

Recording uses sounddevice when available. Transcription sends the WAV to
Gemini's native generateContent endpoint with the same API key the user
already saved (no extra account). Speech out uses the operating system's
voice (Windows SAPI via pyttsx3) so replies work offline and free.
"""
from __future__ import annotations

import base64
import io
import json
import urllib.error
import urllib.request
import wave

GEMINI_NATIVE = "https://generativelanguage.googleapis.com/v1beta"
TRANSCRIBE_MODEL = "gemini-3.8-flash"
MAX_AUDIO_BYTES = 18 * 1024 * 1024


class VoiceError(RuntimeError):
    pass


def record_wav(seconds: float = 8.0, sample_rate: int = 16000) -> bytes:
    """Record mono 16-bit WAV from the default microphone."""
    try:
        import sounddevice as sd
    except Exception as exc:  # pragma: no cover - depends on install
        raise VoiceError("الميكروفون غير جاهز: مكتبة التسجيل غير مثبتة") from exc
    try:
        frames = sd.rec(int(seconds * sample_rate), samplerate=sample_rate,
                        channels=1, dtype="int16")
        sd.wait()
    except Exception as exc:
        raise VoiceError(f"تعذر التسجيل من الميكروفون: {exc}") from exc
    return pcm_to_wav(frames.tobytes(), sample_rate)


def pcm_to_wav(pcm: bytes, sample_rate: int = 16000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return buffer.getvalue()


def transcribe_request(wav: bytes, model: str = TRANSCRIBE_MODEL) -> dict:
    """Build the Gemini native request body (pure, unit-tested)."""
    if len(wav) > MAX_AUDIO_BYTES:
        raise VoiceError("التسجيل طويل جدًا")
    return {
        "contents": [{
            "parts": [
                {"text": "انسخ هذا الكلام العربي حرفيًا كما قيل. "
                         "أعد النص المنسوخ فقط دون أي شرح أو علامات."},
                {"inlineData": {"mimeType": "audio/wav",
                                "data": base64.b64encode(wav).decode()}},
            ],
        }],
        "generationConfig": {"temperature": 0},
    }


def parse_transcript(payload: dict) -> str:
    try:
        parts = payload["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts).strip()
    except Exception as exc:
        raise VoiceError("رد النسخ الصوتي غير مفهوم") from exc
    if not text:
        raise VoiceError("لم أسمع كلامًا واضحًا، حاول مرة أخرى")
    return text


def transcribe(wav: bytes, api_key: str,
               model: str = TRANSCRIBE_MODEL, timeout: float = 60) -> str:
    if not api_key.strip():
        raise VoiceError("أدخل مفتاح Gemini أولًا من الإعدادات")
    url = f"{GEMINI_NATIVE}/models/{model}:generateContent"
    request = urllib.request.Request(
        url,
        data=json.dumps(transcribe_request(wav, model)).encode(),
        headers={"Content-Type": "application/json",
                 "x-goog-api-key": api_key.strip()},
        method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read(2 * 1024 * 1024))
    except urllib.error.HTTPError as exc:
        raise VoiceError(f"فشل النسخ الصوتي: HTTP {exc.code}") from exc
    except Exception as exc:
        raise VoiceError(f"فشل النسخ الصوتي: {exc}") from exc
    return parse_transcript(payload)


def speak(text: str) -> bool:
    """Speak with the OS voice. Returns False when no voice is available."""
    clean = " ".join(str(text).split())[:400]
    if not clean:
        return False
    try:
        import pyttsx3
        engine = pyttsx3.init()
        for voice in engine.getProperty("voices") or []:
            label = f"{getattr(voice, 'name', '')} {getattr(voice, 'id', '')}".lower()
            if "arab" in label or "ar-" in label or "hoda" in label or "naayf" in label:
                engine.setProperty("voice", voice.id)
                break
        engine.say(clean)
        engine.runAndWait()
        engine.stop()
        return True
    except Exception:
        return False
