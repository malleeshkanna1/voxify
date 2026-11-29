import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.core.config import Settings
from app.integrations.elevenlabs.urls import text_to_speech_url


class ElevenLabsSpeechError(RuntimeError):
    """Raised when ElevenLabs speech generation fails."""


class ElevenLabsSpeechClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    def generate(self, voice_id: str, text: str, speed: float = 1.0) -> bytes:
        api_key = self.settings.elevenlabs_api_key.get_secret_value()
        if not api_key:
            raise ElevenLabsSpeechError("ELEVENLABS_API_KEY is missing.")

        model_id = self.settings.elevenlabs_tts_model
        body = {"text": text, "model_id": model_id}
        if model_id.casefold() not in {"eleven_v3", "eleven_v4"}:
            body["voice_settings"] = {"speed": min(1.2, max(0.7, speed))}
        payload = json.dumps(body).encode("utf-8")
        request = Request(
            text_to_speech_url(voice_id),
            data=payload,
            headers={
                "xi-api-key": api_key,
                "Content-Type": "application/json",
                "Accept": "audio/mpeg",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=120) as response:
                audio = response.read()
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            if exc.code in (401, 403):
                message = "ElevenLabs rejected the configured API key or voice access."
            elif exc.code == 404:
                message = "The selected ElevenLabs voice was not found."
            elif exc.code == 429:
                message = "ElevenLabs rate limit or concurrency limit was reached."
            else:
                message = f"ElevenLabs speech generation failed with HTTP {exc.code}."
            raise ElevenLabsSpeechError(f"{message} {detail}".strip()) from exc
        except (URLError, TimeoutError) as exc:
            raise ElevenLabsSpeechError("Unable to reach ElevenLabs for speech generation.") from exc

        if not audio:
            raise ElevenLabsSpeechError("ElevenLabs returned an empty audio file.")
        return audio
