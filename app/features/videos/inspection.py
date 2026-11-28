import json
import logging
import subprocess
from pathlib import Path
from typing import Any

from app.core.config import Settings

logger = logging.getLogger(__name__)


class VideoInspector:
    def __init__(self, settings: Settings):
        self.settings = settings

    def inspect(self, video_path: Path) -> dict[str, Any]:
        command = [
            self.settings.ffprobe_binary,
            "-v", "error",
            "-show_entries", "format=duration:stream=index,codec_type,codec_name:stream_tags=language",
            "-of", "json",
            str(video_path),
        ]
        try:
            completed = subprocess.run(
                command, check=True, capture_output=True, text=True
            )
        except FileNotFoundError as exc:
            raise RuntimeError(
                "ffprobe was not found. Install FFmpeg and add its bin folder to PATH."
            ) from exc
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr.strip() or "Unable to inspect uploaded file."
            raise ValueError(f"Invalid or unreadable video: {detail}") from exc

        try:
            metadata = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise RuntimeError("ffprobe returned invalid metadata.") from exc

        streams = metadata.get("streams", [])
        if not any(stream.get("codec_type") == "video" for stream in streams):
            raise ValueError("The uploaded file does not contain a video stream.")

        metadata["subtitle_streams"] = [
            stream for stream in streams if stream.get("codec_type") == "subtitle"
        ]
        return metadata
