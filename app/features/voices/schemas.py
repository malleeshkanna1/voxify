from datetime import datetime

from pydantic import BaseModel, Field


class VoiceInfo(BaseModel):
    voice_id: str
    name: str
    preview_url: str | None = None
    category: str | None = None
    labels: dict[str, str] = Field(default_factory=dict)
    description: str | None = None


class VoiceListResponse(BaseModel):
    voices: list[VoiceInfo]
    count: int


class SaveVoiceRequest(BaseModel):
    voice_id: str = Field(min_length=1)


class ProjectVoice(VoiceInfo):
    last_used_at: datetime


class SaveProjectVoiceResponse(BaseModel):
    project_id: str
    project_name: str
    voice: ProjectVoice


class RecentProjectVoicesResponse(BaseModel):
    project_id: str
    project_name: str
    voices: list[ProjectVoice]
    count: int
