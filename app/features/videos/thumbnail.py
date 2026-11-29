import logging
import subprocess
from pathlib import Path

from app.core.config import Settings

logger = logging.getLogger(__name__)


class VideoThumbnailService:
    """Extracts a representative JPEG frame from an uploaded video."""

    def __init__(self, settings: Settings):
        self.settings = settings

    def generate(
        self,
        video_path: Path,
        thumbnail_path: Path,
        duration_seconds: float,
    ) -> Path:
        timestamp = min(1.0, max(0.0, duration_seconds / 2))
        thumbnail_path.parent.mkdir(parents=True, exist_ok=True)
        command = [
            self.settings.ffmpeg_binary,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            f"{timestamp:.3f}",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-vf",
            "scale='min(640,iw)':-2",
            "-q:v",
            "3",
            str(thumbnail_path),
        ]
        try:
            subprocess.run(command, check=True, capture_output=True, text=True)
        except FileNotFoundError as exc:
            raise RuntimeError(
                "ffmpeg was not found. Install FFmpeg and add its bin folder to PATH."
            ) from exc
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr.strip() or "Unable to generate a thumbnail from the video."
            raise RuntimeError(detail) from exc

        if not thumbnail_path.is_file() or thumbnail_path.stat().st_size == 0:
            raise RuntimeError("FFmpeg did not produce the video thumbnail.")

        logger.info("Generated video thumbnail: %s", thumbnail_path.name)
        return thumbnail_path
