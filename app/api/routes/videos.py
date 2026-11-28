import asyncio
import time
from typing import Annotated, Literal
from uuid import UUID

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)

from app.api.dependencies import get_video_pipeline
from app.features.videos.pipeline import VideoPipeline
from app.features.videos.schemas import VideoUploadResponse

router = APIRouter(prefix="/videos", tags=["videos"])


@router.websocket("/ws/{video_id}")
async def video_progress(websocket: WebSocket, video_id: str) -> None:
    """Stream persisted video processing events for a client-supplied UUID."""
    await websocket.accept()
    try:
        video_id = str(UUID(video_id))
    except ValueError:
        await websocket.close(code=1008, reason="video_id must be a UUID.")
        return
    repository = websocket.app.state.mongo_repository
    last_sequence = -1
    missing_since = time.monotonic()
    try:
        while True:
            document = await asyncio.to_thread(
                repository.progress_since,
                video_id,
                last_sequence,
            )
            if document is None:
                if time.monotonic() - missing_since > 60:
                    await websocket.close(code=4404, reason="Video job was not created.")
                    return
                await asyncio.sleep(0.5)
                continue

            for event in document["events"]:
                await websocket.send_json(event)
                last_sequence = event["sequence"]

            if document["status"] in {"completed", "failed"}:
                return
            await asyncio.sleep(0.5)
    except WebSocketDisconnect:
        return


@router.post(
    "/upload",
    response_model=VideoUploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Upload a video and queue subtitle processing",
)
async def upload_video(
    background_tasks: BackgroundTasks,
    video: Annotated[UploadFile, File(description="Video file only")],
    project_name: Annotated[str, Form(min_length=1, max_length=120)],
    target_language: Annotated[str, Form(min_length=2, max_length=50)],
    source_language: Annotated[str, Form(min_length=2, max_length=50)] = "Auto detect",
    subtitle_file: Annotated[
        UploadFile | None,
        File(description="Optional source subtitles in .srt format"),
    ] = None,
    speaking_style: Annotated[Literal["Local", "Pure"], Form()] = "Local",
    video_id: Annotated[
        str | None,
        Form(description="Optional UUID; provide it to subscribe to /videos/ws/{video_id} before upload."),
    ] = None,
    project_id: Annotated[
        UUID | None,
        Form(description="Pass the project UUID returned by the first upload to reuse that project."),
    ] = None,
    pipeline: VideoPipeline = Depends(get_video_pipeline),
) -> VideoUploadResponse:
    try:
        prepared = await asyncio.to_thread(
            pipeline.prepare_upload,
            upload=video,
            project_name=project_name,
            target_language=target_language,
            source_language=source_language,
            subtitle_upload=subtitle_file,
            speaking_style=speaking_style,
            requested_video_id=video_id,
            requested_project_id=str(project_id) if project_id else None,
        )
        background_tasks.add_task(pipeline.process_saved_upload, prepared)
        return pipeline.queued_response(prepared)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        video.file.close()
        if subtitle_file is not None:
            subtitle_file.file.close()
