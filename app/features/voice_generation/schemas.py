from pydantic import BaseModel, Field


class GenerateVoiceRequest(BaseModel):
    transcript: str = Field(min_length=1, max_length=5000)
    emotion: str = Field(min_length=1, max_length=60)
    voice_id: str = Field(min_length=1, max_length=200)


class GenerateVoiceResponse(BaseModel):
    project_id: str
    transcript_id: str
    voice_id: str
    generated_voice_path: str
    audio_url: str
    start_seconds: float
    end_seconds: float
    target_duration_seconds: float
    original_generated_duration_seconds: float
    requested_speed: float
    applied_speed: float
