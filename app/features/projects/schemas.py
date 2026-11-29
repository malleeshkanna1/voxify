from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class ProjectVideoProgress(BaseModel):
    stage: str | None = None
    progress: int
    status: str
    message: str | None = None
    created_at: datetime | None = None


class ProjectListItem(BaseModel):
    project_id: str
    project_name: str
    thumbnail: str | None = None
    source_language: str | None = None
    target_language: str | None = None
    status: str
    progress: list[ProjectVideoProgress]
    created_at: datetime


class ProjectListResponse(BaseModel):
    projects: list[ProjectListItem]
    count: int
    limit: int
    offset: int


class ProjectExportLink(BaseModel):
    export_id: str
    export_type: Literal["video", "audio_with_bg", "audio_only"]
    created_at: datetime
    audio_url: str | None = None
    video_url: str | None = None
    audio_type: Literal["dubbed_only", "dubbed_with_background"] | None = None


class ProjectDetailsResponse(BaseModel):
    project_id: str
    project_name: str
    thumbnail: str | None = None
    video: str | None = None
    source_srt: str | None = None
    localized_srt: str | None = None
    source_vtt: str | None = None
    localized_vtt: str | None = None
    audio: str | None = None
    vocals: str | None = None
    no_vocals: str | None = None
    source_language: str | None = None
    detected_language: str | None = None
    target_language: str | None = None
    speaking_style: str | None = None
    subtitle_source: str | None = None
    tts_model: str | None = None
    status: str
    progress: ProjectVideoProgress | None = None
    transcript_count: int = 0
    exports: list[ProjectExportLink] = Field(default_factory=list)
    created_at: datetime


class DeleteProjectResponse(BaseModel):
    project_id: str
    project_name: str
    deleted_video_count: int
    deleted_file_count: int
    deleted_transcription_count: int
    deleted_dialogue_count: int
    deleted_progress_event_count: int
    deleted_export_count: int = 0
    deleted_export_progress_event_count: int = 0
