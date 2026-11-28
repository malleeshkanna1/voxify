from typing import Literal

from pydantic import BaseModel, Field


class VideoUploadResponse(BaseModel):
    video_id: str
    project_id: str
    project_name: str
    status: Literal["queued", "processing", "completed", "failed"] = "queued"
    stage: str = "queued"
    progress: int = Field(ge=0, le=100, default=0)
    message: str | None = None
    subtitle_source: Literal["uploaded", "embedded", "gemini"] | None = None
    detected_language: str | None = None
    target_language: str
    source_language: str
    speaking_style: Literal["Local", "Pure"]
    source_srt_url: str
    localized_srt_url: str
    subtitle_count: int | None = Field(default=None, ge=0)
    vocals_file: str
    vocals_url: str
    no_vocals_file: str
    no_vocals_url: str
