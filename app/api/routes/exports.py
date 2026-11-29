import asyncio
import time
import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, HTTPException, Path, Request, WebSocket, WebSocketDisconnect, status
from starlette.datastructures import URL

from app.core.config import get_settings
from app.features.exports.schemas import CreateExportRequest, CreateExportResponse
from app.features.exports.service import ProjectExportService
from app.infrastructure.database.mongo import MongoVideoRepository
from app.infrastructure.database.mongo_exports import MongoExportRepository
from app.infrastructure.storage.file_storage import FileStorage

router = APIRouter(tags=["exports"])


@router.post(
    "/projects/{project_id}/export",
    response_model=CreateExportResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Export a project's dubbed audio or video",
)
def create_project_export(
    background_tasks: BackgroundTasks,
    request: Request,
    project_id: Annotated[uuid.UUID, Path()],
    payload: CreateExportRequest,
) -> CreateExportResponse:
    project_id_text = str(project_id)
    repository: MongoVideoRepository = request.app.state.mongo_repository
    job = repository.get_project_job(project_id_text)
    if job is None:
        raise HTTPException(status_code=404, detail="project_id was not found.")
    if job.get("status") != "completed":
        raise HTTPException(status_code=409, detail="The project must finish processing before export.")

    export_id = str(uuid.uuid4())
    export_repository: MongoExportRepository = request.app.state.export_repository
    export_repository.create_export(export_id, project_id_text, payload.export_type)
    service = ProjectExportService(
        settings=get_settings(),
        repository=repository,
        export_repository=export_repository,
        storage=request.app.state.file_storage,
    )
    background_tasks.add_task(
        service.process_export,
        export_id,
        project_id_text,
        payload.export_type,
    )

    websocket_url = request.url_for("export_progress", export_id=export_id)
    websocket_url = URL(str(websocket_url)).replace(
        scheme="wss" if request.url.scheme == "https" else "ws"
    )
    return CreateExportResponse(
        export_id=export_id,
        project_id=project_id_text,
        export_type=payload.export_type,
        status="queued",
        progress=0,
        websocket_url=str(websocket_url),
    )


@router.websocket("/exports/ws/{export_id}", name="export_progress")
async def export_progress(websocket: WebSocket, export_id: str) -> None:
    await websocket.accept()
    try:
        export_id = str(uuid.UUID(export_id))
    except ValueError:
        await websocket.close(code=1008, reason="export_id must be a UUID.")
        return

    repository: MongoExportRepository = websocket.app.state.export_repository
    last_sequence = -1
    missing_since = time.monotonic()
    try:
        while True:
            document = await asyncio.to_thread(
                repository.progress_since,
                export_id,
                last_sequence,
            )
            if document is None:
                if time.monotonic() - missing_since > 60:
                    await websocket.close(code=4404, reason="Export job was not found.")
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
