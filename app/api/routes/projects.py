import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request

from app.features.projects.schemas import (
    DeleteProjectResponse,
    ProjectDetailsResponse,
    ProjectListItem,
    ProjectListResponse,
)
from app.features.projects.service import ProjectDetailsService
from app.infrastructure.database.mongo_projects import (
    MongoProjectRepository,
    ProjectHasActiveJobsError,
)
from app.infrastructure.storage.file_storage import FileStorage

router = APIRouter(prefix="/projects", tags=["projects"])
logger = logging.getLogger(__name__)


@router.get(
    "/{project_id}",
    response_model=ProjectDetailsResponse,
    summary="Get project details",
)
def get_project_details(
    request: Request,
    project_id: UUID,
) -> ProjectDetailsResponse:
    service = ProjectDetailsService(
        request.app.state.project_repository,
        request.app.state.mongo_repository,
        request.app.state.export_repository,
    )
    details = service.get(str(project_id))
    if details is None:
        raise HTTPException(status_code=404, detail="project_id was not found.")

    source_srt_file = details.pop("source_srt_file", None)
    localized_srt_file = details.pop("localized_srt_file", None)
    vocals_file = details.pop("source_file", None)
    assets = {
        "thumbnail": details.pop("thumbnail_file", None),
        "video": details.pop("video_file", None),
        "source_srt": source_srt_file,
        "localized_srt": localized_srt_file,
        "source_vtt": source_srt_file,
        "localized_vtt": localized_srt_file,
        "audio": vocals_file,
        "vocals": vocals_file,
        "no_vocals": details.pop("no_vocals_file", None),
    }
    for asset_name, filename in assets.items():
        details[asset_name] = (
            str(
                request.url_for(
                    "get_project_asset",
                    project_id=details["project_id"],
                    asset_name=asset_name,
                )
            )
            if filename
            else None
        )
    for export in details.get("exports", []):
        for field in ("audio_url", "video_url"):
            url = export.get(field)
            if url and url.startswith("/media/"):
                export[field] = str(
                    request.url_for("media", path=url.removeprefix("/media"))
                )
    return ProjectDetailsResponse.model_validate(details)


@router.get("", response_model=ProjectListResponse, summary="List projects")
def list_projects(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ProjectListResponse:
    repository: MongoProjectRepository = request.app.state.project_repository
    project_rows = repository.list_projects(offset=offset, limit=limit)
    projects = []
    for row in project_rows:
        thumbnail_file = row.pop("thumbnail_file", None)
        row["thumbnail"] = (
            str(
                request.url_for(
                    "get_project_asset",
                    project_id=row["project_id"],
                    asset_name="thumbnail",
                )
            )
            if thumbnail_file
            else None
        )
        projects.append(ProjectListItem.model_validate(row))
    return ProjectListResponse(
        projects=projects,
        count=len(projects),
        limit=limit,
        offset=offset,
    )


@router.delete(
    "/{project_id}",
    response_model=DeleteProjectResponse,
    summary="Delete a project and all of its data",
)
def delete_project(request: Request, project_id: UUID) -> DeleteProjectResponse:
    """Delete project data, associated video records, and their stored files."""
    project_repository: MongoProjectRepository = request.app.state.project_repository
    storage: FileStorage = request.app.state.file_storage
    project_id_text = str(project_id)

    try:
        project_data = project_repository.begin_delete_project(project_id_text)
    except ProjectHasActiveJobsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Could not begin project deletion for project_id=%s", project_id_text)
        raise HTTPException(
            status_code=500,
            detail="Could not begin project deletion. Check the server logs and retry.",
        ) from exc

    if project_data is None:
        raise HTTPException(status_code=404, detail="project_id was not found.")

    project_name = project_data
    try:
        deleted_file_count = storage.delete_project_artifacts(project_id_text)
        deleted_records = project_repository.finish_delete_project(project_id_text)
    except Exception as exc:
        logger.exception("Project deletion failed for project_id=%s", project_id_text)
        raise HTTPException(
            status_code=500,
            detail="Project deletion did not finish. Retry the same request to continue cleanup.",
        ) from exc

    return DeleteProjectResponse(
        project_id=project_id_text,
        project_name=project_name,
        deleted_video_count=deleted_records["video_records"],
        deleted_file_count=deleted_file_count,
        deleted_transcription_count=deleted_records["video_records"],
        deleted_dialogue_count=deleted_records["dialogues"],
        deleted_progress_event_count=deleted_records["progress_events"],
        deleted_export_count=deleted_records["exports"],
        deleted_export_progress_event_count=deleted_records["export_progress_events"],
    )
