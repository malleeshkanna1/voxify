from fastapi import APIRouter, HTTPException

from app.core.config import get_settings
from app.features.elevenlabs.schemas import ElevenLabsUsageResponse
from app.features.elevenlabs.service import ElevenLabsUsageError, ElevenLabsUsageService

router = APIRouter(prefix="/elevenlabs", tags=["elevenlabs"])


@router.get("/usage", response_model=ElevenLabsUsageResponse, summary="Get ElevenLabs quota usage")
def get_elevenlabs_usage() -> ElevenLabsUsageResponse:
    """Return used and remaining ElevenLabs characters in the current billing period."""
    try:
        return ElevenLabsUsageService(get_settings()).get_usage()
    except ElevenLabsUsageError as exc:
        status_code = 503 if "missing" in str(exc).lower() else 502
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
