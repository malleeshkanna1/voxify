import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Request

from app.core.config import get_settings
from app.features.voice_generation.schemas import (
    GenerateVoiceRequest,
    GenerateVoiceResponse,
)
from app.features.voice_generation.audio_timing import (
    AudioTimingError,
    AudioTimingService,
)
from app.features.voice_generation.service import (
    ProjectNotFoundError,
    TranscriptNotFoundError,
    TranscriptNotReadyError,
    VoiceGenerationService,
)
from app.infrastructure.database.mongo import MongoVideoRepository
from app.infrastructure.database.mongo_projects import MongoProjectRepository
from app.infrastructure.storage.file_storage import FileStorage
from app.integrations.elevenlabs.speech import (
    ElevenLabsSpeechClient,
    ElevenLabsSpeechError,
)

router = APIRouter(tags=["voice generation"])
logger = logging.getLogger(__name__)


@router.post(
    "/projects/{project_id}/transcriptions/{transcript_id}/generate-voice",
    response_model=GenerateVoiceResponse,
    summary="Generate audio for a transcription segment using ElevenLabs",
)
def generate_transcription_voice(
    request: Request,
    project_id: Annotated[UUID, Path()],
    transcript_id: Annotated[str, Path(pattern=r"^[a-fA-F0-9]{24}$")],
    payload: GenerateVoiceRequest,
) -> GenerateVoiceResponse:
    project_id_text = str(project_id)
    transcript_id = transcript_id.lower()
    storage: FileStorage = request.app.state.file_storage
    repository: MongoVideoRepository = request.app.state.mongo_repository
    project_repository: MongoProjectRepository = request.app.state.project_repository
    audio_url = str(
        request.url_for(
            "get_generated_dialogue_voice",
            project_id=project_id_text,
            transcript_id=transcript_id,
        )
    )
    settings = get_settings()
    service = VoiceGenerationService(
        repository=repository,
        project_repository=project_repository,
        storage=storage,
        speech_client=ElevenLabsSpeechClient(settings),
        audio_timing=AudioTimingService(settings),
    )
    try:
        return service.generate(
            project_id=project_id_text,
            transcript_id=transcript_id,
            payload=payload,
            audio_url=audio_url,
        )
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TranscriptNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TranscriptNotReadyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AudioTimingError as exc:
        logger.exception(
            "Could not fit generated audio project_id=%s transcript_id=%s",
            project_id_text,
            transcript_id,
        )
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except ElevenLabsSpeechError as exc:
        message = str(exc)
        status_code = 503 if "missing" in message.lower() else 502
        if "not found" in message.lower():
            status_code = 404
        elif "rate limit" in message.lower():
            status_code = 429
        raise HTTPException(status_code=status_code, detail=message) from exc
