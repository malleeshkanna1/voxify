from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response

from app.features.media.service import MediaAccessService, MediaAssetNotFoundError

router = APIRouter(prefix="/media", tags=["media"])

MediaAssetName = Literal[
    "thumbnail",
    "video",
    "source_srt",
    "localized_srt",
    "source_vtt",
    "localized_vtt",
    "audio",
    "vocals",
    "no_vocals",
]


@router.head(
    "/projects/{project_id}/{asset_name}",
    name="head_project_asset",
    include_in_schema=False,
)
@router.get("/projects/{project_id}/{asset_name}", name="get_project_asset")
def get_project_asset(
    request: Request,
    project_id: UUID,
    asset_name: MediaAssetName,
) -> Response:
    """Stream the requested video asset or generate WebVTT from its SRT."""
    service: MediaAccessService = request.app.state.media_service
    try:
        asset = service.get_asset(str(project_id), asset_name)
    except MediaAssetNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if request.method == "HEAD":
        if asset.content is not None:
            content_length = len(asset.content)
        elif asset.path is not None:
            content_length = asset.path.stat().st_size
        else:
            raise HTTPException(status_code=404, detail="The requested media file is unavailable.")
        return Response(
            status_code=200,
            media_type=asset.media_type,
            headers={"Content-Length": str(content_length)},
        )

    if asset.content is not None:
        return Response(content=asset.content, media_type=asset.media_type)
    if asset.path is None:
        raise HTTPException(status_code=404, detail="The requested media file is unavailable.")
    return FileResponse(path=asset.path, media_type=asset.media_type)


@router.head(
    "/projects/{project_id}/transcriptions/{transcript_id}/generated-voice",
    name="head_generated_dialogue_voice",
    include_in_schema=False,
)
@router.get(
    "/projects/{project_id}/transcriptions/{transcript_id}/generated-voice",
    name="get_generated_dialogue_voice",
)
def get_generated_dialogue_voice(
    request: Request,
    project_id: UUID,
    transcript_id: str,
) -> Response:
    repository = request.app.state.mongo_repository
    storage = request.app.state.file_storage
    dialogue = repository.get_dialogue(str(project_id), transcript_id)
    filename = dialogue.get("generated_voice_file") if dialogue else None
    if not filename:
        raise HTTPException(status_code=404, detail="Generated voice is not available.")
    try:
        path = storage.generated_dialogue_audio_file(str(project_id), filename)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Generated voice is not available.") from exc
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Generated voice is not available.")

    cache_headers = {
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        "Pragma": "no-cache",
        "Expires": "0",
    }
    if request.method == "HEAD":
        return Response(
            status_code=200,
            media_type="audio/mpeg",
            headers={**cache_headers, "Content-Length": str(path.stat().st_size)},
        )
    return FileResponse(
        path=path,
        media_type="audio/mpeg",
        headers=cache_headers,
    )
