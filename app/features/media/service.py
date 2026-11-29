import mimetypes
import uuid
from dataclasses import dataclass
from pathlib import Path

import srt

from app.infrastructure.database.mongo import MongoVideoRepository
from app.infrastructure.storage.file_storage import FileStorage

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mpeg", ".mpg"}


class MediaAssetNotFoundError(FileNotFoundError):
    """Raised when a requested video asset is unknown or not yet generated."""


@dataclass(frozen=True)
class MediaAsset:
    media_type: str
    path: Path | None = None
    content: bytes | None = None


class MediaAccessService:
    """Resolves direct video, thumbnail, subtitle, and audio asset requests."""

    RESULT_ASSETS = {
        "thumbnail": ("thumbnail.jpg", "image/jpeg"),
        "source_srt": ("source.srt", "application/x-subrip"),
        "localized_srt": ("localized.srt", "application/x-subrip"),
        "audio": ("vocals.wav", "audio/wav"),
        "vocals": ("vocals.wav", "audio/wav"),
        "no_vocals": ("no_vocals.wav", "audio/wav"),
    }

    def __init__(self, repository: MongoVideoRepository, storage: FileStorage):
        self.repository = repository
        self.storage = storage

    def get_asset(self, project_id: str, asset_name: str) -> MediaAsset:
        try:
            safe_project_id = str(uuid.UUID(project_id))
        except ValueError as exc:
            raise MediaAssetNotFoundError("project_id was not found.") from exc

        job = self.repository.get_project_job(safe_project_id)
        if not job:
            raise MediaAssetNotFoundError("project_id was not found.")

        if asset_name in {"source_vtt", "localized_vtt"}:
            subtitle_name = "source.srt" if asset_name == "source_vtt" else "localized.srt"
            subtitle_path = self.storage.results_dir / safe_project_id / subtitle_name
            if not subtitle_path.is_file():
                raise MediaAssetNotFoundError("The requested subtitle file is not available yet.")
            subtitles = list(srt.parse(subtitle_path.read_text(encoding="utf-8-sig")))
            vtt_content = self._to_webvtt(subtitles)
            return MediaAsset("text/vtt; charset=utf-8", content=vtt_content.encode("utf-8"))

        if asset_name == "video":
            extension = Path(job.get("video_file", "")).suffix.lower()
            if extension not in VIDEO_EXTENSIONS:
                raise MediaAssetNotFoundError("The original video file is not available.")
            video_path = self.storage.upload_path(safe_project_id, extension)
            if not video_path.is_file():
                raise MediaAssetNotFoundError("The original video file is not available.")
            media_type = mimetypes.guess_type(video_path.name)[0] or "application/octet-stream"
            return MediaAsset(media_type, path=video_path)

        result_asset = self.RESULT_ASSETS.get(asset_name)
        if result_asset is None:
            raise MediaAssetNotFoundError("Unsupported media asset.")
        filename, media_type = result_asset
        path = self.storage.results_dir / safe_project_id / filename
        if not path.is_file():
            raise MediaAssetNotFoundError("The requested media file is not available yet.")
        return MediaAsset(media_type, path=path)

    @staticmethod
    def _to_webvtt(subtitles: list[srt.Subtitle]) -> str:
        cues = ["WEBVTT", ""]
        for subtitle in subtitles:
            start = MediaAccessService._format_vtt_timestamp(
                subtitle.start.total_seconds()
            )
            end = MediaAccessService._format_vtt_timestamp(
                subtitle.end.total_seconds()
            )
            cues.extend([f"{start} --> {end}", subtitle.content, ""])
        return "\n".join(cues)

    @staticmethod
    def _format_vtt_timestamp(seconds: float) -> str:
        total_milliseconds = max(0, round(seconds * 1000))
        hours, remainder = divmod(total_milliseconds, 3_600_000)
        minutes, remainder = divmod(remainder, 60_000)
        whole_seconds, milliseconds = divmod(remainder, 1000)
        return f"{hours:02}:{minutes:02}:{whole_seconds:02}.{milliseconds:03}"
