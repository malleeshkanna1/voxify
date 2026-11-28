import logging
import shutil
import subprocess
import sys
import tempfile
from collections import deque
from pathlib import Path

import logfire

from app.core.config import Settings

logger = logging.getLogger(__name__)


class AudioSeparationService:
    def __init__(self, settings: Settings):
        self.settings = settings

    def separate(self, video_path: Path, output_dir: Path) -> tuple[Path, Path]:
        output_dir.mkdir(parents=True, exist_ok=True)
        vocals_path = output_dir / "vocals.wav"
        no_vocals_path = output_dir / "no_vocals.wav"

        with tempfile.TemporaryDirectory(prefix="demucs-", dir=output_dir) as temp_dir:
            temp_root = Path(temp_dir)
            extracted_audio = temp_root / "audio.wav"
            command = [
                self.settings.ffmpeg_binary,
                "-y",
                "-i", str(video_path),
                "-vn",
                "-acodec", "pcm_s16le",
                "-ar", "44100",
                "-ac", "2",
                str(extracted_audio),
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

            separated_dir = temp_root / "separated"
            demucs_command = [
                sys.executable,
                "-m", "demucs",
                "-v",
                "--two-stems", "vocals",
                "-n", self.settings.demucs_model,
                "-o", str(separated_dir),
                str(extracted_audio),
            ]
            logger.info(
                "Starting Demucs separation: model=%s input=%s",
                self.settings.demucs_model,
                extracted_audio.name,
            )
            recent_output: deque[str] = deque(maxlen=20)
            try:
                process = subprocess.Popen(
                    demucs_command,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                )
                assert process.stdout is not None
                for line in process.stdout:
                    message = line.strip()
                    if not message:
                        continue
                    recent_output.append(message)
                    logger.info("Demucs: %s", message)
                    logfire.info(
                        "Demucs process output",
                        model=self.settings.demucs_model,
                        output=message,
                    )
                return_code = process.wait()
            except FileNotFoundError as exc:
                raise RuntimeError("Demucs is not installed in the application environment.") from exc
            if return_code != 0:
                detail = "\n".join(recent_output) or "Demucs separation failed."
                raise RuntimeError(f"Demucs exited with code {return_code}: {detail}")

            demucs_output = separated_dir / self.settings.demucs_model / extracted_audio.stem
            generated_vocals = demucs_output / "vocals.wav"
            generated_no_vocals = demucs_output / "no_vocals.wav"
            if not generated_vocals.is_file() or not generated_no_vocals.is_file():
                raise RuntimeError("Demucs did not produce both vocals and no_vocals stems.")
            shutil.copy2(generated_vocals, vocals_path)
            shutil.copy2(generated_no_vocals, no_vocals_path)

        logger.info(
            "Audio separation completed: vocals=%s no_vocals=%s",
            vocals_path.name,
            no_vocals_path.name,
        )
        return vocals_path, no_vocals_path
