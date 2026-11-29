import json
import logging
import math
import os
import subprocess
import tempfile
from pathlib import Path

from app.core.config import Settings

logger = logging.getLogger(__name__)


class AudioTimingError(RuntimeError):
    """Raised when generated audio cannot be measured or fitted to a segment."""


class AudioTimingService:
    def __init__(self, settings: Settings):
        self.settings = settings

    def fit_mp3_to_duration(
        self,
        audio_bytes: bytes,
        target_duration: float,
        destination: Path,
    ) -> tuple[float, float]:
        if not math.isfinite(target_duration) or target_duration <= 0:
            raise AudioTimingError("The transcript segment has an invalid duration.")

        input_path: Path | None = None
        output_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", dir=destination.parent, suffix=".source.mp3", delete=False
            ) as temporary_input:
                input_path = Path(temporary_input.name)
                temporary_input.write(audio_bytes)

            source_duration = self._probe_duration(input_path)
            tempo = source_duration / target_duration
            filters = self._atempo_filters(tempo)
            filters.extend(
                [
                    f"apad=pad_dur={target_duration:.6f}",
                    f"atrim=duration={target_duration:.6f}",
                ]
            )

            with tempfile.NamedTemporaryFile(
                mode="wb", dir=destination.parent, suffix=".fitted.mp3", delete=False
            ) as temporary_output:
                output_path = Path(temporary_output.name)

            command = [
                self.settings.ffmpeg_binary,
                "-hide_banner",
                "-loglevel", "error",
                "-y",
                "-i", str(input_path),
                "-map", "0:a:0",
                "-af", ",".join(filters),
                "-codec:a", "libmp3lame",
                "-q:a", "2",
                str(output_path),
            ]
            subprocess.run(command, check=True, capture_output=True, text=True)
            if not output_path.is_file() or output_path.stat().st_size == 0:
                raise AudioTimingError("FFmpeg produced an empty fitted audio file.")
            os.replace(output_path, destination)
            output_path = None
            logger.info(
                "Fitted generated voice to segment duration target=%.3fs source=%.3fs tempo=%.3f",
                target_duration,
                source_duration,
                tempo,
            )
            return source_duration, tempo
        except FileNotFoundError as exc:
            raise AudioTimingError(
                "FFmpeg and ffprobe are required to fit generated audio to the transcript duration."
            ) from exc
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr.strip() or "FFmpeg could not fit generated audio."
            raise AudioTimingError(detail) from exc
        except json.JSONDecodeError as exc:
            raise AudioTimingError("ffprobe returned invalid audio metadata.") from exc
        finally:
            if input_path is not None:
                input_path.unlink(missing_ok=True)
            if output_path is not None:
                output_path.unlink(missing_ok=True)

    def _probe_duration(self, audio_path: Path) -> float:
        command = [
            self.settings.ffprobe_binary,
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "json",
            str(audio_path),
        ]
        try:
            completed = subprocess.run(
                command,
                check=True,
                capture_output=True,
                text=True,
            )
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr.strip() or "Unable to read generated audio duration."
            raise AudioTimingError(detail) from exc
        value = json.loads(completed.stdout).get("format", {}).get("duration")
        try:
            duration = float(value)
        except (TypeError, ValueError) as exc:
            raise AudioTimingError("Unable to determine generated audio duration.") from exc
        if not math.isfinite(duration) or duration <= 0:
            raise AudioTimingError("Generated audio has an invalid duration.")
        return duration

    @staticmethod
    def _atempo_filters(speed: float) -> list[str]:
        if not math.isfinite(speed) or speed <= 0:
            raise AudioTimingError("Calculated audio playback speed is invalid.")
        filters = []
        remaining = speed
        while remaining > 2:
            filters.append("atempo=2.0")
            remaining /= 2
        while remaining < 0.5:
            filters.append("atempo=0.5")
            remaining /= 0.5
        filters.append(f"atempo={remaining:.6f}")
        return filters
