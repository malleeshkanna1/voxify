from typing import Literal

from pydantic import BaseModel


class CreateExportRequest(BaseModel):
    export_type: Literal["video", "audio_with_bg", "audio_only"]


class CreateExportResponse(BaseModel):
    export_id: str
    project_id: str
    export_type: Literal["video", "audio_with_bg", "audio_only"]
    status: Literal["queued"]
    progress: int
    websocket_url: str
