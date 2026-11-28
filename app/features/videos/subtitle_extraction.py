import logging
import subprocess
from pathlib import Path

from app.core.config import Settings

logger = logging.getLogger(__name__)


class SubtitleExtractor:
    def __init__(self, settings: Settings):
        self.settings = settings

    def extract_first_readable(self, video_path: Path, subtitle_streams: list[dict], output_path: Path) -> bool:
        """Try subtitle streams in order; bitmap tracks may fail SRT conversion."""
        output_path.parent.mkdir(parents=True, exist_ok=True)

        for stream in subtitle_streams:
            stream_index = stream.get("index")
            if stream_index is None:
                continue

            command = [
                self.settings.ffmpeg_binary,
                "-y",
                "-i", str(video_path),
                "-map", f"0:{stream_index}",
                "-c:s", "srt",
                str(output_path),
            ]
            try:
                subprocess.run(
                    command, check=True, capture_output=True, text=True
                )
                if output_path.exists() and output_path.stat().st_size > 0:
                    logger.info("Extracted embedded subtitle stream %s", stream_index)
                    return True
            except FileNotFoundError as exc:
                raise RuntimeError(
                    "ffmpeg was not found. Install FFmpeg and add its bin folder to PATH."
                ) from exc
            except subprocess.CalledProcessError:
                logger.info(
                    "Subtitle stream %s could not be converted to SRT; trying next stream.",
                    stream_index,
                )
            finally:
                # Remove partial/empty files before trying the next stream.
                if output_path.exists() and output_path.stat().st_size == 0:
                    output_path.unlink(missing_ok=True)

        return False
