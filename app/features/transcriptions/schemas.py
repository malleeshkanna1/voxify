from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class TranscriptionItem(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    transcript_id: str = Field(alias="_id")
    sequence: int
    duration: str
    original_language: str
    original_transcript: str
    translated_language: str
    translated_transcript: str
    emotion: list[str] = Field(default_factory=list)
    voice_id: str | None = None
    voice_name: str | None = None
    generated_voice_path: str | None = None
    generated_voice_duration_seconds: float | None = None
    generated_voice_speed: float | None = None


class UpdateTranscriptionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    translated_transcript: str | None = None
    emotion: list[str] | None = None
    voice_id: str | None = None
    # Supply the generated filename; the response returns its media URL here.
    generated_voice_path: str | None = None

    @field_validator("translated_transcript")
    @classmethod
    def validate_transcript(cls, value: str | None) -> str | None:
        if value is None:
            raise ValueError("Transcript text cannot be null; omit it to leave it unchanged.")
        value = value.strip()
        if not value:
            raise ValueError("Transcript text cannot be empty.")
        return value

    @field_validator("emotion")
    @classmethod
    def validate_emotion(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            raise ValueError("Use an empty list to clear emotion tags.")
        return [item.strip() for item in value if item.strip()]

    @field_validator("voice_id")
    @classmethod
    def validate_voice_id(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("voice_id cannot be empty.")
        return value.strip() if value is not None else None

    @field_validator("generated_voice_path")
    @classmethod
    def validate_generated_voice_path(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value or value in {".", ".."} or "/" in value or "\\" in value:
            raise ValueError("generated_voice_path must contain a filename only.")
        return value

    @model_validator(mode="after")
    def require_update_field(self):
        if not self.model_fields_set:
            raise ValueError(
                "Provide at least one field: translated_transcript, emotion, "
                "voice_id, or generated_voice_path."
            )
        return self
