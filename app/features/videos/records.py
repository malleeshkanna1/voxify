from typing import Literal

from pydantic import BaseModel, Field

Pace = Literal["slow", "normal", "fast"]


class SpeakingSpeed(BaseModel):
    pace: Pace
    articulation_rate_wps: float
    articulation_rate_wpm: float
    elapsed_rate_wps: float
    speaker_average_pace: Pace
    speaker_average_wps: float


class SpeakerSpeakingProfile(BaseModel):
    pace: Pace
    articulation_rate_wps: float
    articulation_rate_wpm: float
    elapsed_rate_wps: float
    word_count: int
    voiced_duration: float


class DialogueRecord(BaseModel):
    start: float
    end: float
    speaker: str
    original_text: str
    punctuated_text: str
    translated_text: str
    emotion: str = "neutral"
    delivery: str = "conversational"
    speaking_speed: SpeakingSpeed
    confidence: float | None = None
    audio_tags: list[str] = Field(default_factory=list)
    vocal_events: list[str] = Field(default_factory=list)
    tts_text: str
    tts_vocal_events: list[str] = Field(default_factory=list)
    voice_id: str | None = None
    voice_name: str | None = None
    generated_voice_file: str | None = None
    generated_voice_duration: float | None = None
    generated_voice_speed: float | None = None


class VideoTranscriptionRecord(BaseModel):
    project_id: str
    project_name: str
    video_file: str
    thumbnail_file: str
    source_file: str
    no_vocals_file: str
    source_srt_file: str
    localized_srt_file: str
    subtitle_source: Literal["uploaded", "embedded", "gemini"]
    source_language: str
    detected_language: str | None = None
    target_language: str
    speaking_style: Literal["Local", "Pure"]
    tts_model: str
    speaker_speaking_profiles: dict[str, SpeakerSpeakingProfile]
    dialogues: list[DialogueRecord]
