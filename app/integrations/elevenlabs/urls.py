from urllib.parse import quote

API_BASE_URL = "https://api.elevenlabs.io/v1"
API_V2_BASE_URL = "https://api.elevenlabs.io/v2"

MODELS_URL = f"{API_BASE_URL}/models"
VOICES_URL = f"{API_V2_BASE_URL}/voices"


def voice_details_url(voice_id: str) -> str:
    return f"{API_BASE_URL}/voices/{quote(voice_id, safe='')}"
