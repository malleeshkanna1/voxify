import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.core.config import Settings
from app.features.voices.schemas import VoiceInfo
from app.integrations.elevenlabs.urls import VOICES_URL, voice_details_url


class ElevenLabsVoiceServiceError(RuntimeError):
    """Raised when ElevenLabs cannot provide voice data."""


class ElevenLabsVoiceService:
    def __init__(self, settings: Settings):
        self.settings = settings

    def list_voices(self) -> list[VoiceInfo]:
        all_voices: dict[str, VoiceInfo] = {}
        next_page_token: str | None = None
        seen_tokens: set[str] = set()

        while True:
            params = {
                "page_size": 100,
                "include_total_count": "false",
                "category": "premade",
            }
            if next_page_token:
                params["next_page_token"] = next_page_token
            response = self._request_json(
                f"{VOICES_URL}?{urlencode(params)}",
            )
            voices = response.get("voices")
            if not isinstance(voices, list):
                raise ElevenLabsVoiceServiceError(
                    "ElevenLabs returned an unexpected voices response."
                )
            for voice in voices:
                if not isinstance(voice, dict) or not isinstance(voice.get("voice_id"), str):
                    continue
                normalized = self._normalize_voice(voice)
                if (normalized.category or "").casefold() != "premade":
                    continue
                all_voices[normalized.voice_id] = normalized

            has_more = response.get("has_more") is True
            token = response.get("next_page_token")
            if not has_more or not isinstance(token, str) or token in seen_tokens:
                break
            seen_tokens.add(token)
            next_page_token = token

        return sorted(all_voices.values(), key=lambda voice: voice.name.casefold())

    def get_voice(self, voice_id: str) -> VoiceInfo:
        response = self._request_json(voice_details_url(voice_id))
        if not isinstance(response, dict) or not isinstance(response.get("voice_id"), str):
            raise ElevenLabsVoiceServiceError(
                "ElevenLabs returned an unexpected voice response."
            )
        return self._normalize_voice(response)

    def _request_json(self, url: str) -> dict:
        api_key = self.settings.elevenlabs_api_key.get_secret_value()
        if not api_key:
            raise ElevenLabsVoiceServiceError(
                "ELEVENLABS_API_KEY is missing. Add it to your .env file."
            )

        request = Request(
            url,
            headers={"xi-api-key": api_key, "Accept": "application/json"},
        )
        try:
            with urlopen(request, timeout=20) as response:
                data = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            if exc.code in (401, 403):
                raise ElevenLabsVoiceServiceError(
                    "ElevenLabs rejected the configured API key."
                ) from exc
            if exc.code == 404:
                raise ElevenLabsVoiceServiceError(
                    "The selected ElevenLabs voice was not found."
                ) from exc
                raise ElevenLabsVoiceServiceError(
                    f"ElevenLabs API returned HTTP {exc.code}."
                ) from exc
        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise ElevenLabsVoiceServiceError(
                "Unable to retrieve voice data from ElevenLabs."
            ) from exc
        if not isinstance(data, dict):
            raise ElevenLabsVoiceServiceError("ElevenLabs returned an unexpected response.")
        return data

    @staticmethod
    def _normalize_voice(data: dict) -> VoiceInfo:
        labels = data.get("labels")
        return VoiceInfo(
            voice_id=data["voice_id"],
            name=data.get("name") or data["voice_id"],
            preview_url=data.get("preview_url"),
            category=data.get("category"),
            labels={
                str(key): str(value)
                for key, value in labels.items()
            } if isinstance(labels, dict) else {},
            description=data.get("description"),
        )
