import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.core.config import Settings


class ElevenLabsServiceError(RuntimeError):
    """Raised when ElevenLabs cannot provide the requested data."""


class ElevenLabsService:
    MODELS_URL = "https://api.elevenlabs.io/v1/models"

    def __init__(self, settings: Settings):
        self.settings = settings

    def list_languages(self) -> list[dict]:
        api_key = self.settings.elevenlabs_api_key.get_secret_value()
        if not api_key:
            raise ElevenLabsServiceError(
                "ELEVENLABS_API_KEY is missing. Add it to your .env file."
            )

        request = Request(
            self.MODELS_URL,
            headers={"xi-api-key": api_key, "Accept": "application/json"},
        )
        try:
            with urlopen(request, timeout=15) as response:
                models = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            if exc.code in (401, 403):
                raise ElevenLabsServiceError(
                    "ElevenLabs rejected the configured API key."
                ) from exc
            raise ElevenLabsServiceError(
                f"ElevenLabs API returned HTTP {exc.code}."
            ) from exc
        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise ElevenLabsServiceError(
                "Unable to retrieve languages from ElevenLabs."
            ) from exc

        if not isinstance(models, list):
            raise ElevenLabsServiceError("ElevenLabs returned an unexpected response.")

        languages: dict[str, dict] = {}
        for model in models:
            if not isinstance(model, dict):
                continue
            model_id = model.get("model_id")
            for language in model.get("languages") or []:
                if not isinstance(language, dict):
                    continue
                code = language.get("language_id")
                name = language.get("name")
                if not isinstance(code, str) or not isinstance(name, str):
                    continue
                row = languages.setdefault(
                    code,
                    {"code": code, "name": name, "model_ids": []},
                )
                if isinstance(model_id, str) and model_id not in row["model_ids"]:
                    row["model_ids"].append(model_id)

        return sorted(languages.values(), key=lambda item: item["name"].casefold())
