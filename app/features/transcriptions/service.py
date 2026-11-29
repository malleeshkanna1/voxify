from typing import Any
from urllib.parse import quote

from app.core.config import get_settings
from app.features.transcriptions.schemas import (
    TranscriptionItem,
    UpdateTranscriptionRequest,
)
from app.infrastructure.database.mongo import MongoVideoRepository
from app.infrastructure.database.mongo_projects import MongoProjectRepository


class ProjectTranscriptionsNotReadyError(RuntimeError):
    """Raised while a project's transcription is not available yet."""


class ProjectTranscriptionsService:
    def __init__(
        self,
        repository: MongoVideoRepository,
        project_repository: MongoProjectRepository,
    ):
        self.repository = repository
        self.project_repository = project_repository

    def list_for_project(self, project_id: str) -> list[TranscriptionItem] | None:
        job = self.repository.get_project_job(project_id)
        if job is None:
            return None
        if job.get("status") != "completed":
            raise ProjectTranscriptionsNotReadyError(
                f"Transcription is not ready yet; project status is {job.get('status', 'unknown')}."
            )

        source_language = (
            job.get("source_language")
            or job.get("detected_language")
            or "unknown"
        )
        translated_language = job.get("target_language") or "unknown"
        voice_names = self.project_repository.get_voice_name_map(project_id)
        dialogues = self.repository.get_project_dialogues(project_id)
        return [
            TranscriptionItem(
                sequence=int(dialogue.get("sequence", index)),
                transcript_id=str(dialogue["_id"]),
                duration=self._format_range(
                    dialogue.get("start", 0),
                    dialogue.get("end", 0),
                ),
                original_language=source_language,
                original_transcript=dialogue.get("original_text", ""),
                translated_language=translated_language,
                translated_transcript=dialogue.get("translated_text", ""),
                emotion=self._emotions(dialogue),
                voice_id=dialogue.get("voice_id"),
                voice_name=dialogue.get("voice_name")
                or voice_names.get(dialogue.get("voice_id")),
                generated_voice_path=self._generated_voice_url(
                    project_id,
                    str(dialogue["_id"]),
                    dialogue.get("generated_voice_file"),
                ),
                generated_voice_duration_seconds=dialogue.get("generated_voice_duration"),
                generated_voice_speed=dialogue.get("generated_voice_speed"),
            )
            for index, dialogue in enumerate(dialogues)
        ]

    def update_transcription(
        self,
        project_id: str,
        transcript_id: str,
        payload: UpdateTranscriptionRequest,
    ) -> bool:
        job = self.repository.get_project_job(project_id)
        if job is None or job.get("status") != "completed":
            return False
        dialogues = self.repository.get_project_dialogues(project_id)
        current = next(
            (dialogue for dialogue in dialogues if str(dialogue.get("_id")) == transcript_id),
            None,
        )
        if current is None:
            return False

        fields = payload.model_fields_set
        updates: dict[str, Any] = {}
        if "translated_transcript" in fields:
            updates["translated_text"] = payload.translated_transcript
        if "emotion" in fields:
            emotions = payload.emotion or []
            updates["audio_tags"] = emotions
            updates["emotion"] = emotions[0] if emotions else "neutral"
        if "voice_id" in fields:
            updates["voice_id"] = payload.voice_id
            updates["voice_name"] = (
                self.project_repository.get_voice_name_map(project_id).get(payload.voice_id)
                if payload.voice_id
                else None
            )
        if "generated_voice_path" in fields:
            updates["generated_voice_file"] = payload.generated_voice_path

        updated_tags = updates.get("audio_tags", current.get("audio_tags") or [])
        translated_text = updates.get(
            "translated_text",
            current.get("translated_text", ""),
        )
        tts_tags = [
            tag if tag.startswith("[") and tag.endswith("]") else f"[{tag}]"
            for tag in updated_tags
        ]
        updates["tts_text"] = f"{' '.join(tts_tags)} {translated_text}".strip()
        return self.repository.update_dialogue(project_id, transcript_id, updates)

    @staticmethod
    def _emotions(dialogue: dict[str, Any]) -> list[str]:
        tags = dialogue.get("audio_tags") or []
        if tags:
            return [str(tag) for tag in tags]
        emotion = dialogue.get("emotion")
        if emotion and str(emotion).casefold() != "neutral":
            return [str(emotion)]
        return []

    @staticmethod
    def _format_range(start: Any, end: Any) -> str:
        return f"{ProjectTranscriptionsService._format_timestamp(start)} - " \
            f"{ProjectTranscriptionsService._format_timestamp(end)}"

    @staticmethod
    def _format_timestamp(value: Any) -> str:
        try:
            seconds = max(0, int(float(value)))
        except (TypeError, ValueError):
            seconds = 0
        minutes, whole_seconds = divmod(seconds, 60)
        return f"{minutes:02d}:{whole_seconds:02d}"

    @staticmethod
    def _generated_voice_url(
        project_id: str,
        transcript_id: str,
        filename: str | None,
    ) -> str | None:
        if not filename:
            return None
        prefix = get_settings().api_v1_prefix.rstrip("/")
        return (
            f"{prefix}/media/projects/{project_id}/transcriptions/"
            f"{quote(transcript_id)}/generated-voice?v={quote(filename)}"
        )
