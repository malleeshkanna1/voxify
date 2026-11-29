import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.core.config import Settings
from app.features.elevenlabs.schemas import ElevenLabsUsageResponse
from app.integrations.elevenlabs.urls import SUBSCRIPTION_URL


class ElevenLabsUsageError(RuntimeError):
    """Raised when ElevenLabs usage data cannot be retrieved."""


class ElevenLabsUsageService:
    def __init__(self, settings: Settings):
        self.settings = settings

    def get_usage(self) -> ElevenLabsUsageResponse:
        api_key = self.settings.elevenlabs_api_key.get_secret_value()
        if not api_key:
            raise ElevenLabsUsageError("ELEVENLABS_API_KEY is missing.")

        request = Request(
            SUBSCRIPTION_URL,
            headers={"xi-api-key": api_key, "Accept": "application/json"},
        )
        try:
            with urlopen(request, timeout=20) as response:
                data = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            if exc.code in (401, 403):
                message = "ElevenLabs rejected the configured API key."
            else:
                message = f"ElevenLabs subscription API returned HTTP {exc.code}."
            raise ElevenLabsUsageError(message) from exc
        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise ElevenLabsUsageError("Unable to retrieve ElevenLabs usage data.") from exc

        if not isinstance(data, dict):
            raise ElevenLabsUsageError("ElevenLabs returned an unexpected subscription response.")
        try:
            used = max(0, int(data["character_count"]))
            limit = max(0, int(data["character_limit"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise ElevenLabsUsageError("ElevenLabs subscription response has no character quota.") from exc

        available = max(0, limit - used)
        percentage_available = (available / limit * 100) if limit else 0.0
        percentage_used = (used / limit * 100) if limit else 0.0
        return ElevenLabsUsageResponse(
            tier=str(data.get("tier", "unknown")),
            characters_used=used,
            characters_available=available,
            character_limit=limit,
            percentage_used=round(min(100.0, percentage_used), 2),
            percentage_available=round(min(100.0, percentage_available), 2),
        )
