import logging
import math
import shutil
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import logfire
import srt
from fastapi import UploadFile

from app.core.config import Settings
from app.features.videos.audio_separation import AudioSeparationService
from app.features.videos.inspection import VideoInspector
from app.features.videos.localization import SubtitleLocalizationService
from app.features.videos.record_builder import build_video_record
from app.features.videos.schemas import VideoUploadResponse
from app.features.videos.subtitle_extraction import SubtitleExtractor
from app.features.videos.thumbnail import VideoThumbnailService
from app.features.videos.transcription import (
    GeminiTranscriptionService,
    TranscriptSegment,
)
from app.infrastructure.database.mongo import MongoVideoRepository
from app.infrastructure.database.mongo_projects import MongoProjectRepository
from app.infrastructure.storage.file_storage import FileStorage

logger = logging.getLogger(__name__)

ALLOWED_VIDEO_EXTENSIONS = {
    ".mp4",
    ".mov",
    ".mkv",
    ".avi",
    ".webm",
    ".m4v",
    ".mpeg",
    ".mpg",
}


@dataclass(frozen=True)
class PreparedVideoUpload:
    project_id: str
    project_name: str
    video_path: Path
    subtitle_path: Path | None
    original_name: str
    source_language: str
    target_language: str
    speaking_style: str


class VideoPipeline:
    def __init__(
        self,
        settings: Settings,
        storage: FileStorage,
        inspector: VideoInspector,
        extractor: SubtitleExtractor,
        transcriber: GeminiTranscriptionService,
        localizer: SubtitleLocalizationService,
        audio_separator: AudioSeparationService,
        repository: MongoVideoRepository,
        project_repository: MongoProjectRepository,
        thumbnailer: VideoThumbnailService,
    ):
        self.settings = settings
        self.storage = storage
        self.inspector = inspector
        self.extractor = extractor
        self.transcriber = transcriber
        self.localizer = localizer
        self.audio_separator = audio_separator
        self.repository = repository
        self.project_repository = project_repository
        self.thumbnailer = thumbnailer

    def prepare_upload(
        self,
        upload: UploadFile,
        project_name: str,
        target_language: str,
        source_language: str,
        subtitle_upload: UploadFile | None,
        speaking_style: str,
    ) -> PreparedVideoUpload:
        original_name = Path(upload.filename or "").name
        extension = Path(original_name).suffix.lower()

        if extension not in ALLOWED_VIDEO_EXTENSIONS:
            raise ValueError(
                "Unsupported file type. Upload a video file: MP4, MOV, MKV, AVI, WEBM, M4V, MPEG or MPG."
            )
        if not target_language.strip():
            raise ValueError("target_language cannot be empty.")
        if not project_name.strip():
            raise ValueError("project_name cannot be empty.")
        source_language = source_language.strip() or "auto"
        speaking_style = speaking_style.strip().lower()
        if speaking_style not in {"local", "pure"}:
            raise ValueError("speaking_style must be either 'Local' or 'Pure'.")
        speaking_style = speaking_style.title()
        project_id = str(uuid.uuid4())
        video_path = self.storage.upload_path(project_id, extension)
        subtitle_path = None
        if subtitle_upload is not None:
            subtitle_name = Path(subtitle_upload.filename or "").name
            if Path(subtitle_name).suffix.lower() != ".srt":
                raise ValueError("subtitle_file must be an .srt file.")
            subtitle_path = self.storage.subtitle_upload_path(project_id)
        try:
            self._save_upload(upload, video_path)
            if subtitle_path is not None and subtitle_upload is not None:
                self._save_upload(subtitle_upload, subtitle_path)
            project_name = self.project_repository.create_project(
                project_id=project_id,
                project_name=project_name,
            )
        except Exception:
            video_path.unlink(missing_ok=True)
            if subtitle_path is not None:
                subtitle_path.unlink(missing_ok=True)
            raise

        first_event = {
            "project_id": project_id,
            "sequence": 0,
            "stage": "queued",
            "progress": 10,
            "status": "queued",
            "message": "Upload saved; video processing has been queued.",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            self.repository.create_job(
                project_id,
                first_event,
                metadata={
                    "project_id": project_id,
                    "project_name": project_name,
                    "source_language": source_language,
                    "target_language": target_language.strip(),
                    "speaking_style": speaking_style,
                    "video_file": original_name,
                    "thumbnail_file": "thumbnail.jpg",
                },
            )
        except Exception:
            video_path.unlink(missing_ok=True)
            if subtitle_path is not None:
                subtitle_path.unlink(missing_ok=True)
            raise

        logger.info("project_id=%s stage=queued progress=10", project_id)
        logfire.info(
            "Video processing queued",
            project_id=project_id,
            filename=original_name,
            project_name=project_name.strip(),
            target_language=target_language,
        )
        return PreparedVideoUpload(
            project_id=project_id,
            video_path=video_path,
            project_name=project_name,
            subtitle_path=subtitle_path,
            original_name=original_name,
            source_language=source_language,
            target_language=target_language.strip(),
            speaking_style=speaking_style,
        )

    def queued_response(self, prepared: PreparedVideoUpload) -> VideoUploadResponse:
        project_id = prepared.project_id
        return VideoUploadResponse(
            project_id=prepared.project_id,
            project_name=prepared.project_name,
            status="queued",
            stage="queued",
            progress=10,
            message="Upload saved; processing has been queued. Follow progress on the WebSocket.",
            progress_ws_url=(
                f"{self.settings.api_v1_prefix.rstrip('/')}/videos/ws/{project_id}"
            ),
            target_language=prepared.target_language,
            source_language=prepared.source_language,
            speaking_style=prepared.speaking_style,
            source_srt_url=f"/api/v1/media/projects/{project_id}/source_srt",
            localized_srt_url=f"/api/v1/media/projects/{project_id}/localized_srt",
            thumbnail_file="thumbnail.jpg",
            thumbnail_url=f"/api/v1/media/projects/{project_id}/thumbnail",
            vocals_file="vocals.wav",
            vocals_url=f"/api/v1/media/projects/{project_id}/audio",
            no_vocals_file="no_vocals.wav",
            no_vocals_url=f"/api/v1/media/projects/{project_id}/no_vocals",
        )

    def process_saved_upload(self, prepared: PreparedVideoUpload) -> None:
        project_id = prepared.project_id
        video_path = prepared.video_path
        original_name = prepared.original_name
        project_name = prepared.project_name
        source_language = prepared.source_language
        target_language = prepared.target_language
        speaking_style = prepared.speaking_style
        sequence = 1

        def make_event(
            stage: str,
            progress: int,
            message: str,
            status: str = "processing",
        ) -> dict:
            nonlocal sequence
            event = {
                "project_id": project_id,
                "sequence": sequence,
                "stage": stage,
                "progress": progress,
                "status": status,
                "message": message,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            sequence += 1
            return event

        def log_event(event: dict) -> None:
            logger.info(
                "project_id=%s stage=%s progress=%d status=%s message=%s",
                project_id,
                event["stage"],
                event["progress"],
                event["status"],
                event["message"],
            )
            logfire.info(
                "Video processing progress",
                project_id=project_id,
                stage=event["stage"],
                progress=event["progress"],
                status=event["status"],
                message=event["message"],
            )

        def report(stage: str, progress: int, message: str, status: str = "processing") -> None:
            event = make_event(stage, progress, message, status)
            self.repository.append_progress(project_id, event)
            log_event(event)

        try:
            report("validating", 12, "Inspecting video metadata.")
            metadata = self.inspector.inspect(video_path)
            duration_seconds = self._validate_duration(metadata)
            result_dir = self.storage.result_dir(project_id)

            report("generating_thumbnail", 14, "Generating a video thumbnail with FFmpeg.")
            thumbnail_path = self.thumbnailer.generate(
                video_path=video_path,
                thumbnail_path=result_dir / "thumbnail.jpg",
                duration_seconds=duration_seconds,
            )

            report("extracting_audio", 16, "Extracting audio track with FFmpeg.")
            report("separating_audio", 20, "Separating vocals from accompaniment with Demucs.")
            vocals_path, no_vocals_path = self.audio_separator.separate(
                video_path=video_path,
                output_dir=result_dir,
            )
            report("audio_separated", 40, "Saved vocals.wav and no_vocals.wav.")

            source_srt = result_dir / "source.srt"
            localized_srt = result_dir / "localized.srt"
            detect_automatically = source_language.casefold() in {
                "auto",
                "auto detect",
                "autodetect",
            }
            detected_language = None

            if prepared.subtitle_path is not None:
                try:
                    uploaded_srt_text = prepared.subtitle_path.read_text(encoding="utf-8-sig")
                    uploaded_subtitles = list(srt.parse(uploaded_srt_text))
                except Exception as exc:
                    raise ValueError(f"Unable to read uploaded subtitle SRT: {exc}") from exc
                if not uploaded_subtitles:
                    raise ValueError("The uploaded subtitle SRT contains no subtitle entries.")
                source_srt.write_text(srt.compose(uploaded_subtitles), encoding="utf-8")
                subtitle_source = "uploaded"
                transcript_segments = self._segments_from_srt(source_srt)
                report("analyzing_subtitles", 48, "Analyzing uploaded subtitle timing and dialogue metadata.")
                if detect_automatically:
                    detected_language = self.transcriber.detect_language_from_text(
                        "\n".join(row.content for row in uploaded_subtitles)
                    )
            else:
                embedded_subtitles = metadata.get("subtitle_streams", [])
                extracted = self.extractor.extract_first_readable(
                    video_path=video_path,
                    subtitle_streams=embedded_subtitles,
                    output_path=source_srt,
                )

                if extracted:
                    subtitle_source = "embedded"
                    transcript_segments = self._segments_from_srt(source_srt)
                    report("subtitles_extracted", 48, "Using embedded subtitles as the source transcript.")
                    if detect_automatically:
                        detected_language = self.transcriber.detect_language_from_text(
                            "\n".join(segment.text for segment in transcript_segments)
                        )
                else:
                    subtitle_source = "gemini"
                    report("transcribing", 48, "Transcribing vocals.wav with Gemini.")

                    def transcription_progress(completed: int, total: int) -> None:
                        value = 48 + int(17 * completed / max(total, 1))
                        report(
                            "transcribing",
                            value,
                            f"Gemini transcription chunk {completed} of {total} completed.",
                        )

                    transcription = self.transcriber.transcribe(
                        source_audio=vocals_path,
                        output_srt=source_srt,
                        duration_seconds=duration_seconds,
                        progress_callback=transcription_progress,
                        source_language=None if detect_automatically else source_language,
                    )
                    transcript_segments = transcription.segments
                    detected_language = transcription.detected_language

            resolved_source_language = (
                (detected_language or "unknown")
                if detect_automatically
                else source_language
            )
            if speaking_style == "Local":
                report("localizing", 68, "Localizing subtitles with Gemini in a natural local speaking style.")

                def localization_progress(completed: int, total: int) -> None:
                    value = 68 + int(20 * completed / max(total, 1))
                    report(
                        "localizing",
                        value,
                        f"Localization batch {completed} of {total} completed.",
                    )

                self.localizer.localize_file(
                    source_srt=source_srt,
                    output_srt=localized_srt,
                    target_language=target_language,
                    speaking_style=speaking_style,
                    progress_callback=localization_progress,
                )
            else:
                shutil.copyfile(source_srt, localized_srt)
                report("localizing_skipped", 88, "Pure speaking style selected; kept source subtitles unchanged.")

            record = build_video_record(
                project_id=project_id,
                project_name=project_name,
                video_file=original_name,
                thumbnail_file=thumbnail_path.name,
                vocals_file=vocals_path,
                no_vocals_file=no_vocals_path,
                source_srt=source_srt,
                localized_srt=localized_srt,
                subtitle_source=subtitle_source,
                source_language=resolved_source_language,
                detected_language=detected_language,
                target_language=target_language,
                speaking_style=speaking_style,
                tts_model=self.settings.elevenlabs_tts_model,
                transcript_segments=transcript_segments,
            )
            report("saving", 95, "Saving transcription and file metadata to MongoDB.")
            completion_event = make_event(
                "completed",
                100,
                "Video processing completed.",
                status="completed",
            )
            self.repository.complete_job(
                project_id,
                record.model_dump(mode="python"),
                completion_event,
            )
            log_event(completion_event)
        except Exception as exc:
            logger.exception("Video processing failed for project_id=%s", project_id)
            logfire.error("Video processing failed", project_id=project_id, error=str(exc))
            try:
                failure_event = make_event(
                    "failed",
                    100,
                    "Video processing failed.",
                    status="failed",
                )
                self.repository.fail_job(project_id, str(exc), failure_event)
                log_event(failure_event)
            except Exception:
                logger.exception("Failed to persist processing failure for project_id=%s", project_id)

    def _validate_duration(self, metadata: dict) -> float:
        raw_duration = metadata.get("format", {}).get("duration")
        try:
            duration_seconds = float(raw_duration)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "Unable to determine video duration; "
                f"videos must be {self.settings.max_video_duration_minutes} minutes or shorter."
            ) from exc
        if not math.isfinite(duration_seconds) or duration_seconds <= 0:
            raise ValueError(
                "Unable to determine video duration; "
                f"videos must be {self.settings.max_video_duration_minutes} minutes or shorter."
            )
        if duration_seconds > self.settings.max_video_duration_seconds:
            raise ValueError(
                f"Video exceeds the {self.settings.max_video_duration_minutes}-minute duration limit."
            )
        return duration_seconds

    @staticmethod
    def _segments_from_srt(source_srt: Path) -> list[TranscriptSegment]:
        subtitles = list(srt.parse(source_srt.read_text(encoding="utf-8-sig")))
        return [
            TranscriptSegment(
                start_seconds=subtitle.start.total_seconds(),
                end_seconds=subtitle.end.total_seconds(),
                text=subtitle.content.strip(),
                punctuated_text=subtitle.content.strip(),
            )
            for subtitle in subtitles
        ]

    def _save_upload(
        self,
        upload: UploadFile,
        destination: Path,
        progress_callback: Callable[[int, int | None], None] | None = None,
    ) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        total_bytes = 0
        expected_bytes = getattr(upload, "size", None)

        try:
            with destination.open("wb") as output:
                while chunk := upload.file.read(1024 * 1024):
                    total_bytes += len(chunk)
                    if total_bytes > self.settings.max_upload_size_bytes:
                        raise ValueError(
                            f"Video exceeds the {self.settings.max_upload_size_mb} MB upload limit."
                        )
                    output.write(chunk)
                    if progress_callback:
                        progress_callback(total_bytes, expected_bytes)
        except Exception:
            destination.unlink(missing_ok=True)
            raise

        if total_bytes == 0:
            destination.unlink(missing_ok=True)
            raise ValueError("Uploaded video is empty.")
