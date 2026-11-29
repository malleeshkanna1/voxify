from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Request

from app.features.transcriptions.schemas import (
    TranscriptionItem,
    UpdateTranscriptionRequest,
)
from app.features.transcriptions.service import ProjectTranscriptionsService
from app.infrastructure.database.mongo import MongoVideoRepository

router = APIRouter(tags=["transcriptions"])


@router.get(
    "/projects/{project_id}/transcriptions",
    response_model=list[TranscriptionItem],
    summary="Get a project's transcription segments",
)
def get_project_transcriptions(
    request: Request,
    project_id: Annotated[UUID, Path()],
) -> list[TranscriptionItem]:
    repository: MongoVideoRepository = request.app.state.mongo_repository
    service = ProjectTranscriptionsService(
        repository,
        request.app.state.project_repository,
    )
    try:
        transcriptions = service.list_for_project(str(project_id))
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if transcriptions is None:
        raise HTTPException(status_code=404, detail="project_id was not found.")
    return transcriptions


@router.patch(
    "/projects/{project_id}/transcriptions/{transcript_id}",
    response_model=TranscriptionItem,
    summary="Save a voice selection or generated audio filename for a segment",
)
def update_transcription_voice(
    request: Request,
    project_id: Annotated[UUID, Path()],
    transcript_id: Annotated[str, Path(min_length=24, max_length=24)],
    payload: UpdateTranscriptionRequest,
) -> TranscriptionItem:
    repository: MongoVideoRepository = request.app.state.mongo_repository
    service = ProjectTranscriptionsService(
        repository,
        request.app.state.project_repository,
    )
    project_id_text = str(project_id)
    job = repository.get_project_job(project_id_text)
    if job is None:
        raise HTTPException(status_code=404, detail="project_id was not found.")
    if job.get("status") != "completed":
        raise HTTPException(status_code=409, detail="Transcription is not ready yet.")

    if not service.update_transcription(project_id_text, transcript_id, payload):
        raise HTTPException(status_code=404, detail="Transcription id was not found.")

    item = next(
        (
            row
            for row in service.list_for_project(project_id_text) or []
            if row.transcript_id == transcript_id
        ),
        None,
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Transcription id was not found.")
    return item
