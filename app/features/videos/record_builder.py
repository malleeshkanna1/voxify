from pathlib import Path

import srt

from app.features.videos.records import (
    DialogueRecord,
    SpeakerSpeakingProfile,
    SpeakingSpeed,
    VideoTranscriptionRecord,
)
from app.features.videos.transcription import TranscriptSegment


def build_video_record(
    *,
    project_id: str,
    project_name: str,
    video_file: str,
    thumbnail_file: str,
    vocals_file: Path,
    no_vocals_file: Path,
    source_srt: Path,
    localized_srt: Path,
    subtitle_source: str,
    source_language: str,
    detected_language: str | None,
    target_language: str,
    speaking_style: str,
    tts_model: str,
    transcript_segments: list[TranscriptSegment],
) -> VideoTranscriptionRecord:
    source_rows = list(srt.parse(source_srt.read_text(encoding="utf-8-sig")))
    localized_rows = list(srt.parse(localized_srt.read_text(encoding="utf-8-sig")))
    if len(source_rows) != len(localized_rows):
        raise RuntimeError("Source and localized subtitles do not have matching entries.")

    raw_dialogues: list[dict] = []
    speaker_totals: dict[str, dict] = {}

    if transcript_segments and len(transcript_segments) != len(source_rows):
        raise RuntimeError("Transcript annotations do not match the source subtitle entries.")

    for index, (source, localized) in enumerate(
        zip(source_rows, localized_rows, strict=True)
    ):
        start = source.start.total_seconds()
        end = source.end.total_seconds()
        transcript_segment = transcript_segments[index] if transcript_segments else None
        speaker = transcript_segment.speaker if transcript_segment else "spk:0"
        original = transcript_segment.text if transcript_segment else source.content.strip()
        punctuated = (
            transcript_segment.punctuated_text
            if transcript_segment and transcript_segment.punctuated_text
            else original
        )
        duration = max(end - start, 0.001)
        word_count = len(original.split())
        rate_wps = word_count / duration
        speaker_totals.setdefault(
            speaker,
            {"word_count": 0, "duration": 0.0},
        )
        speaker_totals[speaker]["word_count"] += word_count
        speaker_totals[speaker]["duration"] += duration
        raw_dialogues.append(
            {
                "start": start,
                "end": end,
                "speaker": speaker,
                "original_text": original,
                "punctuated_text": punctuated,
                "translated_text": localized.content.strip(),
                "emotion": transcript_segment.emotion if transcript_segment else "neutral",
                "delivery": transcript_segment.delivery if transcript_segment else "conversational",
                "confidence": transcript_segment.confidence if transcript_segment else None,
                "audio_tags": list(transcript_segment.audio_tags) if transcript_segment else [],
                "vocal_events": list(transcript_segment.vocal_events) if transcript_segment else [],
                "tts_vocal_events": list(transcript_segment.vocal_events) if transcript_segment else [],
                "word_count": word_count,
                "duration": duration,
                "rate_wps": rate_wps,
            }
        )

    profiles: dict[str, SpeakerSpeakingProfile] = {}
    for speaker, totals in speaker_totals.items():
        duration = max(totals["duration"], 0.001)
        words = totals["word_count"]
        rate = words / duration
        pace = _pace(rate)
        profiles[speaker] = SpeakerSpeakingProfile(
            pace=pace,
            articulation_rate_wps=round(rate, 2),
            articulation_rate_wpm=round(rate * 60, 1),
            elapsed_rate_wps=round(rate, 2),
            word_count=words,
            voiced_duration=round(duration, 2),
        )

    dialogues = []
    for row in raw_dialogues:
        profile = profiles[row["speaker"]]
        emotion = row["emotion"]
        tags = row["audio_tags"]
        if not tags and emotion.lower() != "neutral":
            tags = [f"[{emotion}]"]
        translation = row["translated_text"]
        tts_text = f"{' '.join(tags)} {translation}".strip()
        dialogues.append(
            DialogueRecord(
                start=row["start"],
                end=row["end"],
                speaker=row["speaker"],
                original_text=row["original_text"],
                punctuated_text=row["punctuated_text"],
                translated_text=translation,
                emotion=emotion,
                delivery=row["delivery"],
                speaking_speed=SpeakingSpeed(
                    pace=_pace(row["rate_wps"]),
                    articulation_rate_wps=round(row["rate_wps"], 2),
                    articulation_rate_wpm=round(row["rate_wps"] * 60, 1),
                    elapsed_rate_wps=round(row["rate_wps"], 2),
                    speaker_average_pace=profile.pace,
                    speaker_average_wps=profile.articulation_rate_wps,
                ),
                confidence=row["confidence"],
                audio_tags=tags,
                vocal_events=row["vocal_events"],
                tts_text=tts_text,
                tts_vocal_events=row["tts_vocal_events"],
            )
        )

    return VideoTranscriptionRecord(
        project_id=project_id,
        project_name=project_name,
        video_file=video_file,
        thumbnail_file=thumbnail_file,
        source_file=vocals_file.name,
        no_vocals_file=no_vocals_file.name,
        source_srt_file=source_srt.name,
        localized_srt_file=localized_srt.name,
        subtitle_source=subtitle_source,
        source_language=source_language,
        detected_language=detected_language,
        target_language=target_language,
        speaking_style=speaking_style,
        tts_model=tts_model,
        speaker_speaking_profiles=profiles,
        dialogues=dialogues,
    )


def _pace(rate_wps: float) -> str:
    if rate_wps < 2.5:
        return "slow"
    if rate_wps >= 4.9:
        return "fast"
    return "normal"
