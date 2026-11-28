from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Query, Request

from app.core.config import get_settings
from app.features.voices.schemas import (
    RecentProjectVoicesResponse,
    SaveProjectVoiceResponse,
    SaveVoiceRequest,
    VoiceListResponse,
)
from app.features.voices.service import (
    ElevenLabsVoiceService,
    ElevenLabsVoiceServiceError,
)
from app.infrastructure.database.mongo_projects import MongoProjectRepository

router = APIRouter(tags=["voices"])


@router.get(
    "/voices", response_model=VoiceListResponse, summary="List ElevenLabs voices"
)
def list_voices() -> VoiceListResponse:
    """List available ElevenLabs voices, including their audio preview URLs."""
    service = ElevenLabsVoiceService(get_settings())
    try:
        voices = service.list_voices()
    except ElevenLabsVoiceServiceError as exc:
        status_code = 503 if "missing" in str(exc).lower() else 502
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    return VoiceListResponse(voices=voices, count=len(voices))


@router.post(
    "/projects/{project_id}/voices",
    response_model=SaveProjectVoiceResponse,
    summary="Save a selected voice to a project",
)
def save_project_voice(
    request: Request,
    project_id: Annotated[UUID, Path()],
    payload: SaveVoiceRequest,
) -> SaveProjectVoiceResponse:
    """Fetch the selected voice from ElevenLabs and add it to project recents."""
    repository: MongoProjectRepository = request.app.state.project_repository
    project_id_text = str(project_id)
    project_name = repository.get_project_name(project_id_text)
    if project_name is None:
        raise HTTPException(status_code=404, detail="project_id was not found.")

    try:
        voice = ElevenLabsVoiceService(get_settings()).get_voice(payload.voice_id)
    except ElevenLabsVoiceServiceError as exc:
        message = str(exc)
        if "missing" in message.lower():
            status_code = 503
        elif "not found" in message.lower():
            status_code = 404
        else:
            status_code = 502
        raise HTTPException(status_code=status_code, detail=message) from exc

    saved_voice = repository.save_recent_voice(project_id_text, voice)
    return SaveProjectVoiceResponse(
        project_id=project_id_text,
        project_name=project_name,
        voice=saved_voice,
    )


@router.get(
    "/projects/{project_id}/voices/recent",
    response_model=RecentProjectVoicesResponse,
    summary="List recently used voices for a project",
)
def list_recent_project_voices(
    request: Request,
    project_id: Annotated[UUID, Path()],
    limit: Annotated[int, Query(ge=1, le=10)] = 10,
) -> RecentProjectVoicesResponse:
    repository: MongoProjectRepository = request.app.state.project_repository
    project_id_text = str(project_id)
    project_name = repository.get_project_name(project_id_text)
    if project_name is None:
        raise HTTPException(status_code=404, detail="project_id was not found.")
    voices = repository.list_recent_voices(project_id_text, limit=limit)
    return RecentProjectVoicesResponse(
        project_id=project_id_text,
        project_name=project_name,
        voices=voices,
        count=len(voices),
    )
