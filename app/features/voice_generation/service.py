import logging
import math
from urllib.parse import quote

from app.features.voice_generation.schemas import (
    GenerateVoiceRequest,
    GenerateVoiceResponse,
)
from app.features.voice_generation.audio_timing import AudioTimingService
from app.infrastructure.database.mongo import MongoVideoRepository
from app.infrastructure.database.mongo_projects import MongoProjectRepository
from app.infrastructure.storage.file_storage import FileStorage
from app.integrations.elevenlabs.speech import ElevenLabsSpeechClient

logger = logging.getLogger(__name__)


class ProjectNotFoundError(LookupError):
    pass


class TranscriptNotFoundError(LookupError):
    pass


class TranscriptNotReadyError(RuntimeError):
    pass


class VoiceGenerationService:
    def __init__(
        self,
        repository: MongoVideoRepository,
        project_repository: MongoProjectRepository,
        storage: FileStorage,
        speech_client: ElevenLabsSpeechClient,
        audio_timing: AudioTimingService,
    ):
        self.repository = repository
        self.project_repository = project_repository
        self.storage = storage
        self.speech_client = speech_client
        self.audio_timing = audio_timing

    def generate(
        self,
        project_id: str,
        transcript_id: str,
        payload: GenerateVoiceRequest,
        audio_url: str,
    ) -> GenerateVoiceResponse:
        job = self.repository.get_project_job(project_id)
        if job is None:
            raise ProjectNotFoundError("project_id was not found.")
        if job.get("status") != "completed":
            raise TranscriptNotReadyError("The project's transcription is not ready yet.")
        dialogue = self.repository.get_dialogue(project_id, transcript_id)
        if dialogue is None:
            raise TranscriptNotFoundError("transcript_id was not found in this project.")
        old_audio_filename = dialogue.get("generated_voice_file")

        try:
            start = float(dialogue["start"])
            end = float(dialogue["end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise TranscriptNotReadyError(
                "This transcription segment is missing start/end timing metadata."
            ) from exc
        target_duration = end - start
        if not math.isfinite(target_duration) or target_duration <= 0:
            raise TranscriptNotReadyError("This transcription segment has invalid timing metadata.")

        requested_speed = self._requested_speed(payload.transcript, dialogue, target_duration)

        emotion = payload.emotion.strip().strip("[]").strip()
        speech_text = payload.transcript.strip()
        if emotion and emotion.casefold() != "neutral":
            speech_text = f"[{emotion}] {speech_text}"
        audio = self.speech_client.generate(
            payload.voice_id.strip(),
            speech_text,
            speed=requested_speed,
        )
        audio_path = self.storage.generated_dialogue_audio_path(project_id, transcript_id)
        original_audio_duration, applied_speed = self.audio_timing.fit_mp3_to_duration(
            audio,
            target_duration,
            audio_path,
        )

        emotion_tag = f"[{emotion}]" if emotion and emotion.casefold() != "neutral" else None
        updates = {
            "voice_id": payload.voice_id.strip(),
            "voice_name": self.project_repository.get_voice_name_map(project_id).get(
                payload.voice_id.strip()
            ),
            "generated_voice_file": audio_path.name,
            "emotion": emotion or "neutral",
            "audio_tags": [emotion_tag] if emotion_tag else [],
            "translated_text": payload.transcript.strip(),
            "tts_text": speech_text,
            "generated_voice_duration": target_duration,
            "generated_voice_speed": applied_speed,
        }
        try:
            updated = self.repository.update_dialogue(project_id, transcript_id, updates)
        except Exception:
            audio_path.unlink(missing_ok=True)
            raise
        if not updated:
            audio_path.unlink(missing_ok=True)
            raise TranscriptNotFoundError("transcript_id was not found in this project.")

        if old_audio_filename and old_audio_filename != audio_path.name:
            old_audio_path = self.storage.generated_dialogue_audio_file(
                project_id,
                old_audio_filename,
            )
            old_audio_path.unlink(missing_ok=True)

        versioned_audio_url = f"{audio_url}?v={quote(audio_path.name)}"

        logger.info(
            "Generated ElevenLabs dialogue audio project_id=%s transcript_id=%s voice_id=%s",
            project_id,
            transcript_id,
            payload.voice_id,
        )
        return GenerateVoiceResponse(
            project_id=project_id,
            transcript_id=transcript_id,
            voice_id=payload.voice_id,
            generated_voice_path=versioned_audio_url,
            audio_url=versioned_audio_url,
            start_seconds=start,
            end_seconds=end,
            target_duration_seconds=target_duration,
            original_generated_duration_seconds=original_audio_duration,
            requested_speed=requested_speed,
            applied_speed=applied_speed,
        )

    @staticmethod
    def _requested_speed(
        transcript: str,
        dialogue: dict,
        target_duration: float,
    ) -> float:
        speaking_speed = dialogue.get("speaking_speed") or {}
        try:
            source_words_per_second = float(
                speaking_speed.get("articulation_rate_wps")
                or speaking_speed.get("speaker_average_wps")
            )
        except (TypeError, ValueError):
            source_words_per_second = 0
        word_count = len(transcript.split())
        if source_words_per_second > 0 and word_count > 0:
            return min(
                1.2,
                max(0.7, (word_count / target_duration) / source_words_per_second),
            )
        pace = speaking_speed.get("pace") or speaking_speed.get("speaker_average_pace")
        return {"slow": 0.85, "normal": 1.0, "fast": 1.15}.get(pace, 1.0)
