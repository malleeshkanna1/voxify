import json
import logging
import math
import re
import subprocess
import tempfile
import time
from datetime import timedelta
from pathlib import Path
from typing import Callable

import srt
from google import genai
from google.genai import types
from pydantic import BaseModel, Field, model_validator

from app.core.config import Settings

logger = logging.getLogger(__name__)

CHUNK_SECONDS = 120
CHUNK_OVERLAP_SECONDS = 2
PAUSE_SPLIT_SECONDS = 0.4
FILE_PROCESSING_TIMEOUT_SECONDS = 600


class TranscriptWord(BaseModel):
    start_seconds: float = Field(description="Word start time in seconds from the clip start.")
    end_seconds: float = Field(description="Word end time in seconds from the clip start.")
    text: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_timestamps(self) -> "TranscriptWord":
        if self.start_seconds < 0 or self.end_seconds <= self.start_seconds:
            raise ValueError("Word end must be after its non-negative start.")
        return self


class TranscriptSegment(BaseModel):
    start_seconds: float = Field(description="Start time in seconds from the clip start.")
    end_seconds: float = Field(description="End time in seconds from the clip start.")
    text: str = Field(min_length=1)
    punctuated_text: str | None = None
    speaker: str = "spk:0"
    emotion: str = "neutral"
    delivery: str = "conversational"
    confidence: float | None = None
    audio_tags: list[str] = Field(default_factory=list)
    vocal_events: list[str] = Field(default_factory=list)
    words: list[TranscriptWord] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_timestamps(self) -> "TranscriptSegment":
        if self.start_seconds < 0 or self.end_seconds <= self.start_seconds:
            raise ValueError("Transcript segment end must be after its non-negative start.")
        return self


class GeminiTranscriptSegment(TranscriptSegment):
    words: list[TranscriptWord]


class TranscriptChunk(BaseModel):
    detected_language: str = Field(min_length=1)
    segments: list[GeminiTranscriptSegment]


class DetectedLanguage(BaseModel):
    language: str = Field(min_length=2)


class TranscriptionOutput(BaseModel):
    detected_language: str
    segments: list[TranscriptSegment]


class GeminiTranscriptionService:
    """Transcribe an audio file with Gemini and write timed SRT subtitles."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._client: genai.Client | None = None

    @property
    def client(self) -> genai.Client:
        if self._client is None:
            api_key = self.settings.gemini_api_key.get_secret_value()
            if not api_key:
                raise RuntimeError("GEMINI_API_KEY is missing. Add it to your .env file.")
            self._client = genai.Client(api_key=api_key)
        return self._client

    def transcribe(
        self,
        source_audio: Path,
        output_srt: Path,
        duration_seconds: float,
        progress_callback: Callable[[int, int], None] | None = None,
        source_language: str | None = None,
    ) -> TranscriptionOutput:
        if duration_seconds <= 0:
            raise RuntimeError("Unable to determine the video duration for transcription.")

        all_segments: list[TranscriptSegment] = []
        detected_language: str | None = None
        total_chunks = math.ceil(duration_seconds / CHUNK_SECONDS)

        try:
            with tempfile.TemporaryDirectory(prefix="video-dubber-audio-") as temp_dir:
                for chunk_number in range(math.ceil(duration_seconds / CHUNK_SECONDS)):
                    chunk_start = chunk_number * CHUNK_SECONDS
                    audio_start = max(0, chunk_start - CHUNK_OVERLAP_SECONDS)
                    audio_duration = min(
                        CHUNK_SECONDS + (chunk_start - audio_start),
                        duration_seconds - audio_start,
                    )
                    chunk_audio_path = Path(temp_dir) / f"audio-{chunk_number:04d}.mp3"
                    self._extract_audio_chunk(
                        source_audio=source_audio,
                        audio_path=chunk_audio_path,
                        start_seconds=audio_start,
                        duration_seconds=audio_duration,
                    )
                    chunk = self._transcribe_audio_chunk(chunk_audio_path, source_language)
                    detected_language = detected_language or chunk.detected_language

                    for segment in self._split_segments_at_pauses(chunk.segments):
                        if chunk_number and segment.start_seconds < CHUNK_OVERLAP_SECONDS:
                            continue
                        start = max(0, audio_start + segment.start_seconds)
                        end = max(start, audio_start + segment.end_seconds)
                        text = segment.text.strip()
                        if not text or end <= start:
                            continue
                        all_segments.append(
                            TranscriptSegment(
                                start_seconds=start,
                                end_seconds=end,
                                text=text,
                                punctuated_text=segment.punctuated_text or text,
                                speaker=segment.speaker,
                                emotion=segment.emotion,
                                delivery=segment.delivery,
                                confidence=segment.confidence,
                                audio_tags=segment.audio_tags,
                                vocal_events=segment.vocal_events,
                            )
                        )
                    if progress_callback:
                        progress_callback(chunk_number + 1, total_chunks)
        except RuntimeError:
            raise
        except Exception as exc:
            logger.exception("Gemini transcription failed")
            raise RuntimeError(f"Gemini transcription failed: {exc}") from exc

        if not all_segments:
            raise RuntimeError("Gemini could not detect any speech in the video.")

        output_srt.parent.mkdir(parents=True, exist_ok=True)
        subtitles = [
            srt.Subtitle(
                index=index,
                start=timedelta(seconds=segment.start_seconds),
                end=timedelta(seconds=segment.end_seconds),
                content=segment.punctuated_text or segment.text,
            )
            for index, segment in enumerate(all_segments, start=1)
        ]
        output_srt.write_text(srt.compose(subtitles), encoding="utf-8")
        logger.info(
            "Gemini transcribed %d subtitle segments in %s",
            len(all_segments),
            detected_language,
        )
        return TranscriptionOutput(
            detected_language=detected_language or "unknown",
            segments=all_segments,
        )

    def detect_language_from_text(self, text: str) -> str:
        sample = text.strip()[:12000]
        if not sample:
            return "unknown"
        response = self.client.models.generate_content(
            model=self.settings.gemini_model,
            contents=(
                "Identify the primary language used in this subtitle text. Return its common "
                "language name and ISO 639-1 code (for example, Hindi (hi)). Do not translate "
                "or summarize the text.\n\n"
                f"Subtitle text:\n{sample}"
            ),
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=DetectedLanguage,
                temperature=0,
            ),
        )
        if isinstance(response.parsed, DetectedLanguage):
            return response.parsed.language.strip()
        if response.parsed is not None:
            return DetectedLanguage.model_validate(response.parsed).language.strip()
        if response.text:
            return DetectedLanguage.model_validate_json(response.text).language.strip()
        raise RuntimeError("Gemini could not detect the source subtitle language.")

    def _extract_audio_chunk(
        self,
        source_audio: Path,
        audio_path: Path,
        start_seconds: float,
        duration_seconds: float,
    ) -> None:
        command = [
            self.settings.ffmpeg_binary,
            "-y",
            "-ss", str(start_seconds),
            "-i", str(source_audio),
            "-t", str(duration_seconds),
            "-vn",
            "-ac", "1",
            "-ar", "16000",
            "-b:a", "64k",
            str(audio_path),
        ]
        try:
            subprocess.run(command, check=True, capture_output=True, text=True)
        except FileNotFoundError as exc:
            raise RuntimeError(
                "ffmpeg was not found. Install FFmpeg and add its bin folder to PATH."
            ) from exc
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr.strip() or "Unable to extract audio from the video."
            raise RuntimeError(detail) from exc

    @staticmethod
    def _split_segments_at_pauses(
        segments: list[TranscriptSegment],
    ) -> list[TranscriptSegment]:
        """Split Gemini segments at measured word gaps while preserving annotations."""
        split_segments: list[TranscriptSegment] = []
        for segment in segments:
            words = sorted(segment.words, key=lambda word: word.start_seconds)
            if not words:
                split_segments.append(segment)
                continue

            groups: list[list[TranscriptWord]] = [[words[0]]]
            for word in words[1:]:
                previous = groups[-1][-1]
                gap = word.start_seconds - previous.end_seconds
                if gap >= PAUSE_SPLIT_SECONDS:
                    groups.append([word])
                else:
                    groups[-1].append(word)

            for group in groups:
                text = " ".join(word.text.strip() for word in group if word.text.strip())
                text = re.sub(r"\s+([,.;:!?।])", r"\1", text).strip()
                if not text:
                    continue
                split_segments.append(
                    TranscriptSegment(
                        start_seconds=group[0].start_seconds,
                        end_seconds=group[-1].end_seconds,
                        text=text,
                        punctuated_text=text,
                        speaker=segment.speaker,
                        emotion=segment.emotion,
                        delivery=segment.delivery,
                        confidence=segment.confidence,
                        audio_tags=segment.audio_tags,
                        vocal_events=segment.vocal_events,
                    )
                )
        return split_segments

    def _transcribe_audio_chunk(
        self,
        audio_path: Path,
        source_language: str | None = None,
    ) -> TranscriptChunk:
        uploaded_file = None
        try:
            uploaded_file = self.client.files.upload(
                file=audio_path,
                config=types.UploadFileConfig(mime_type="audio/mpeg"),
            )
            if not uploaded_file.name:
                raise RuntimeError("Gemini did not return an uploaded audio file name.")

            deadline = time.monotonic() + FILE_PROCESSING_TIMEOUT_SECONDS
            while uploaded_file.state != types.FileState.ACTIVE:
                if uploaded_file.state == types.FileState.FAILED:
                    raise RuntimeError("Gemini failed to process an audio chunk.")
                if time.monotonic() >= deadline:
                    raise RuntimeError("Gemini audio processing timed out.")
                time.sleep(2)
                uploaded_file = self.client.files.get(name=uploaded_file.name)

            response = self.client.models.generate_content(
                model=self.settings.gemini_model,
                contents=[
                    uploaded_file,
                    (
                        f"Transcribe all spoken dialogue in this audio in {source_language}. "
                        if source_language
                        else "Transcribe all spoken dialogue in this audio in its original language. "
                    )
                    + (
                        "Return phrase-sized segments with accurate start and end times in "
                        "seconds measured from the beginning of this audio clip. Split into a "
                        "new segment whenever there is an audible pause of 0.4 seconds or more, "
                        "even when the same speaker continues the same sentence or thought. "
                        "Treat each pause as a hard boundary: end the previous segment before "
                        "the pause and start the next segment after it. Never combine dialogue "
                        "across a pause, and do not return one long segment for continuous speech. "
                        "Keep every spoken word exactly once and in order. "
                        "For every segment, also return a `words` array with each individual "
                        "word's text and estimated start/end times in seconds, based on where "
                        "the word is heard in the audio. Keep word times inside the segment, "
                        "preserve audible silent gaps between words, and do not stretch word "
                        "times to fill pauses. "
                        "Do not translate or summarize. Include the detected language name or code. "
                        "Punctuate each spoken segment naturally. Assign a stable speaker ID "
                        "such as spk:0 to each distinguishable speaker. For each segment, infer "
                        "a concise emotion and delivery label, an optional confidence from 0 to 1, "
                        "and audio tags or vocal events only when clearly audible."
                    ),
                ],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=TranscriptChunk,
                    temperature=0,
                    max_output_tokens=16384,
                ),
            )
            if response.parsed is not None:
                if isinstance(response.parsed, TranscriptChunk):
                    return response.parsed
                return TranscriptChunk.model_validate(response.parsed)
            if response.text:
                return TranscriptChunk.model_validate(json.loads(response.text))
            raise RuntimeError("Gemini returned an empty transcription.")
        finally:
            if uploaded_file is not None and uploaded_file.name:
                try:
                    self.client.files.delete(name=uploaded_file.name)
                except Exception:
                    logger.warning("Unable to delete temporary Gemini audio upload")
