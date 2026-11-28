from fastapi import APIRouter, HTTPException

from app.core.config import get_settings
from app.features.languages.service import ElevenLabsService, ElevenLabsServiceError

router = APIRouter(prefix="/languages", tags=["languages"])


@router.get("", summary="List languages supported by ElevenLabs models")
def list_languages() -> dict:
    """Return the deduplicated languages exposed by this ElevenLabs account's models."""
    service = ElevenLabsService(get_settings())
    try:
        languages = service.list_languages()
    except ElevenLabsServiceError as exc:
        status_code = 503 if "missing" in str(exc).lower() else 502
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    return {"languages": languages, "count": len(languages)}
