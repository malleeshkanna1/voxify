from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Video Localizer API"
    app_env: str = "development"
    api_v1_prefix: str = "/api/v1"
    storage_dir: Path = Path("storage")
    max_upload_size_mb: int = 15
    max_video_duration_minutes: int = 15

    mongodb_uri: SecretStr = SecretStr("mongodb://localhost:27017")
    mongodb_database: str = "video_dubber"
    mongodb_collection: str = "transcriptions"
    demucs_model: str = "htdemucs"

    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = "gemini-3.8-flash"

    elevenlabs_api_key: SecretStr = SecretStr("")
    elevenlabs_tts_model: str = "eleven_v3"

    ffmpeg_binary: str = "ffmpeg"
    ffprobe_binary: str = "ffprobe"

    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def max_video_duration_seconds(self) -> int:
        return self.max_video_duration_minutes * 60


@lru_cache
def get_settings() -> Settings:
    return Settings()
