import json
import logging
import math
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable

from app.core.config import Settings
from app.infrastructure.database.mongo import MongoVideoRepository
from app.infrastructure.database.mongo_exports import MongoExportRepository
from app.infrastructure.storage.file_storage import FileStorage

logger = logging.getLogger(__name__)
ExportProgressCallback = Callable[[str, int, str], None]


class ProjectExportError(RuntimeError):
    """Raised when source files or project data cannot be exported."""


class ProjectExportService:
    def __init__(
        self,
        settings: Settings,
        repository: MongoVideoRepository,
        export_repository: MongoExportRepository,
        storage: FileStorage,
    ):
        self.settings = settings
        self.repository = repository
        self.export_repository = export_repository
        self.storage = storage

    def process_export(self, export_id: str, project_id: str, export_type: str) -> None:
        sequence = 0

        def report(
            stage: str,
            percent: int,
            message: str,
            status: str = "processing",
            **extra: Any,
        ) -> None:
            nonlocal sequence
            sequence += 1
            event = self.export_repository.make_event(
                export_id,
                project_id,
                sequence,
                stage,
                percent,
                status,
                message,
                **extra,
            )
            self.export_repository.append_event(event)
            logger.info(
                "Export project_id=%s export_id=%s stage=%s progress=%d status=%s",
                project_id,
                export_id,
                stage,
                percent,
                status,
            )

        export_dir = self.storage.result_dir(project_id) / "exports"
        export_dir.mkdir(parents=True, exist_ok=True)
        dubbed_audio_path = export_dir / f"{export_id}_dubbed.mp3"
        mixed_audio_path = export_dir / f"{export_id}_audio_with_bg.mp3"
        video_path = export_dir / f"{export_id}_video.mp4"
        filter_path: Path | None = None
        try:
            report("validating", 5, "Validating project media and transcript segments.")
            job = self.repository.get_project_job(project_id)
            if not job or job.get("status") != "completed":
                raise ProjectExportError("The project must finish processing before export.")
            dialogues = self.repository.get_project_dialogues(project_id)
            if not dialogues:
                raise ProjectExportError("The project has no transcription dialogue segments to export.")

            video_file = job.get("video_file")
            if not video_file:
                raise ProjectExportError("The original video file is missing from project metadata.")
            video_path_source = self.storage.upload_path(
                project_id,
                Path(video_file).suffix.lower(),
            )
            if not video_path_source.is_file():
                raise ProjectExportError("The original project video file is missing from storage.")

            vocals_path = self.storage.results_dir / project_id / "vocals.wav"
            if not vocals_path.is_file():
                raise ProjectExportError("The project's vocals.wav source file is missing.")
            total_duration = self._probe_duration(video_path_source)
            if total_duration <= 0:
                raise ProjectExportError("Could not determine the source video's duration.")

            generated_count = sum(
                1 for dialogue in dialogues
                if dialogue.get("generated_voice_file")
                and self._generated_path(project_id, dialogue["generated_voice_file"]).is_file()
            )
            fallback_count = len(dialogues) - generated_count
            report(
                "preparing_segments",
                10,
                f"Arranging {len(dialogues)} segments ({generated_count} generated, {fallback_count} original vocal fallback).",
            )

            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                suffix=".ffgraph",
                dir=export_dir,
                delete=False,
            ) as filter_file:
                filter_path = Path(filter_file.name)
                graph, input_args = self._build_audio_graph(
                    project_id=project_id,
                    dialogues=dialogues,
                    vocals_path=vocals_path,
                    total_duration=total_duration,
                    report=report,
                )
                filter_file.write(graph)

            report("assembling_audio", 55, "Rendering the timeline-aligned dubbed audio track.")
            audio_command = [
                self.settings.ffmpeg_binary,
                "-hide_banner", "-loglevel", "error", "-y",
                "-progress", "pipe:1", "-nostats",
                *input_args,
                "-filter_complex_script", str(filter_path),
                "-map", "[outa]",
                "-t", f"{total_duration:.6f}",
                "-codec:a", "libmp3lame", "-q:a", "2",
                str(dubbed_audio_path),
            ]
            self._run_ffmpeg(
                audio_command,
                total_duration,
                lambda fraction: report(
                    "assembling_audio",
                    55 + int(25 * fraction),
                    "Rendering timeline-aligned dubbed audio.",
                ),
            )

            result: dict[str, Any] = {
                "duration_seconds": total_duration,
                "generated_segment_count": generated_count,
                "fallback_segment_count": fallback_count,
            }

            if export_type == "audio_only":
                result["audio_url"] = self._media_url(
                    project_id,
                    "exports",
                    dubbed_audio_path.name,
                )
                result["audio_type"] = "dubbed_only"
                result["background_included"] = False
            elif export_type in {"audio_with_bg", "video"}:
                no_vocals_path = self.storage.results_dir / project_id / "no_vocals.wav"
                if not no_vocals_path.is_file():
                    raise ProjectExportError("The project's no_vocals.wav background track is missing.")

                if export_type == "audio_with_bg":
                    report("mixing_background", 82, "Mixing dubbed dialogue with the no-vocals background track.")
                    self._mix_background_audio(
                        no_vocals_path,
                        dubbed_audio_path,
                        mixed_audio_path,
                        total_duration,
                        lambda fraction: report(
                            "mixing_background",
                            82 + int(17 * fraction),
                            "Mixing dubbed dialogue with background audio.",
                        ),
                    )
                    dubbed_audio_path.unlink(missing_ok=True)
                    result["audio_url"] = self._media_url(
                        project_id,
                        "exports",
                        mixed_audio_path.name,
                    )
                    result["audio_type"] = "dubbed_with_background"
                    result["background_included"] = True
                else:
                    report("muxing_video", 82, "Combining dubbed audio with the background and original video.")
                    self._mux_video(
                        video_path_source,
                        no_vocals_path,
                        dubbed_audio_path,
                        video_path,
                        total_duration,
                        lambda fraction: report(
                            "muxing_video",
                            82 + int(17 * fraction),
                            "Muxing video, background, and dubbed audio.",
                        ),
                    )
                    result["video_url"] = self._media_url(project_id, "exports", video_path.name)
                    result["audio_url"] = self._media_url(
                        project_id,
                        "exports",
                        dubbed_audio_path.name,
                    )
                    result["audio_type"] = "dubbed_only"
                    result["background_included"] = True

            if export_type == "video":
                result["export_type"] = "video"
            elif export_type == "audio_with_bg":
                result["export_type"] = "audio_with_bg"
            else:
                result["export_type"] = "audio_only"

            report(
                "completed",
                100,
                "Project export completed.",
                status="completed",
                result=result,
            )
            self._remove_previous_exports(project_id, export_id, export_dir)
        except Exception as exc:
            dubbed_audio_path.unlink(missing_ok=True)
            mixed_audio_path.unlink(missing_ok=True)
            video_path.unlink(missing_ok=True)
            logger.exception("Export failed project_id=%s export_id=%s", project_id, export_id)
            report(
                "failed",
                100,
                "Project export failed.",
                status="failed",
                error=str(exc),
            )
        finally:
            if filter_path is not None:
                filter_path.unlink(missing_ok=True)

    def _remove_previous_exports(
        self,
        project_id: str,
        keep_export_id: str,
        export_dir: Path,
    ) -> None:
        """Keep only this successful export's media and database records."""
        try:
            old_export_ids = self.export_repository.delete_previous_project_exports(
                project_id,
                keep_export_id,
            )
            for old_export_id in old_export_ids:
                for suffix in ("_dubbed.mp3", "_audio_with_bg.mp3", "_video.mp4"):
                    (export_dir / f"{old_export_id}{suffix}").unlink(missing_ok=True)
            if old_export_ids:
                logger.info(
                    "Removed %d previous exports and their media for project_id=%s",
                    len(old_export_ids),
                    project_id,
                )
        except Exception:
            # Cleanup must not turn a completed export into a failed export.
            logger.exception("Could not remove previous exports for project_id=%s", project_id)

    def _build_audio_graph(
        self,
        project_id: str,
        dialogues: list[dict[str, Any]],
        vocals_path: Path,
        total_duration: float,
        report: ExportProgressCallback,
    ) -> tuple[str, list[str]]:
        input_args = ["-i", str(vocals_path)]
        graph = [
            f"anullsrc=r=44100:cl=stereo,atrim=duration={total_duration:.6f},asetpts=PTS-STARTPTS[base]"
        ]
        clip_labels = []
        next_input_index = 1
        for index, dialogue in enumerate(dialogues):
            start = self._finite_float(dialogue.get("start"), 0.0)
            end = self._finite_float(dialogue.get("end"), 0.0)
            start = min(total_duration, max(0.0, start))
            end = min(total_duration, max(start, end))
            duration = end - start
            if duration <= 0:
                continue

            filename = dialogue.get("generated_voice_file")
            generated_path = self._generated_path(project_id, filename) if filename else None
            label = f"clip{index}"
            if generated_path is not None and generated_path.is_file():
                input_args.extend(["-i", str(generated_path)])
                graph.append(
                    f"[{next_input_index}:a:0]atrim=duration={duration:.6f},"
                    f"asetpts=PTS-STARTPTS,aformat=sample_rates=44100:channel_layouts=stereo,"
                    f"apad=whole_dur={duration:.6f},atrim=duration={duration:.6f},"
                    f"adelay={round(start * 1000)}|{round(start * 1000)}[{label}]"
                )
                next_input_index += 1
                segment_type = "generated audio"
            else:
                graph.append(
                    f"[0:a:0]atrim=start={start:.6f}:end={end:.6f},"
                    f"asetpts=PTS-STARTPTS,aformat=sample_rates=44100:channel_layouts=stereo,"
                    f"apad=whole_dur={duration:.6f},atrim=duration={duration:.6f},"
                    f"adelay={round(start * 1000)}|{round(start * 1000)}[{label}]"
                )
                segment_type = "vocals.wav fallback"
            clip_labels.append(f"[{label}]")
            report(
                "preparing_segments",
                10 + int(40 * (index + 1) / max(len(dialogues), 1)),
                f"Segment {index + 1} of {len(dialogues)} will use {segment_type}.",
            )

        if not clip_labels:
            raise ProjectExportError("No dialogue segments have valid start/end times.")
        graph.append(
            f"[base]{''.join(clip_labels)}amix=inputs={len(clip_labels) + 1}:"
            f"duration=first:dropout_transition=0:normalize=0,"
            f"atrim=duration={total_duration:.6f}[outa]"
        )
        return ";\n".join(graph), input_args

    def _mux_video(
        self,
        video_path: Path,
        background_path: Path,
        dubbed_audio_path: Path,
        output_path: Path,
        duration: float,
        progress: Callable[[float], None],
    ) -> None:
        command = [
            self.settings.ffmpeg_binary,
            "-hide_banner", "-loglevel", "error", "-y",
            "-progress", "pipe:1", "-nostats",
            "-i", str(video_path),
            "-i", str(background_path),
            "-i", str(dubbed_audio_path),
            "-filter_complex",
            self._background_mix_filter(
                duration,
                background_input=1,
                dubbed_input=2,
            ),
            "-map", "0:v:0",
            "-map", "[aout]",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "23",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "192k",
            "-t", f"{duration:.6f}",
            "-movflags", "+faststart",
            str(output_path),
        ]
        self._run_ffmpeg(command, duration, progress)

    def _mix_background_audio(
        self,
        background_path: Path,
        dubbed_audio_path: Path,
        output_path: Path,
        duration: float,
        progress: Callable[[float], None],
    ) -> None:
        command = [
            self.settings.ffmpeg_binary,
            "-hide_banner", "-loglevel", "error", "-y",
            "-progress", "pipe:1", "-nostats",
            "-i", str(background_path),
            "-i", str(dubbed_audio_path),
            "-filter_complex",
            self._background_mix_filter(duration),
            "-map", "[aout]",
            "-t", f"{duration:.6f}",
            "-codec:a", "libmp3lame",
            "-q:a", "2",
            str(output_path),
        ]
        self._run_ffmpeg(command, duration, progress)

    @staticmethod
    def _background_mix_filter(
        duration: float,
        background_input: int = 0,
        dubbed_input: int = 1,
    ) -> str:
        return (
            f"[{background_input}:a:0]atrim=duration={duration:.6f},asetpts=PTS-STARTPTS,"
            "aformat=sample_rates=44100:channel_layouts=stereo,"
            f"apad=whole_dur={duration:.6f},atrim=duration={duration:.6f},volume=0.75[bg];"
            f"[{dubbed_input}:a:0]atrim=duration={duration:.6f},asetpts=PTS-STARTPTS,"
            "aformat=sample_rates=44100:channel_layouts=stereo[voice];"
            "[bg][voice]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
            f"alimiter=limit=0.95,atrim=duration={duration:.6f}[aout]"
        )

    def _run_ffmpeg(
        self,
        command: list[str],
        duration: float,
        progress: Callable[[float], None],
    ) -> None:
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except FileNotFoundError as exc:
            raise ProjectExportError("FFmpeg was not found. Install FFmpeg and add it to PATH.") from exc

        assert process.stdout is not None
        last_fraction = -1.0
        out_time_seconds = 0.0
        for line in process.stdout:
            key, separator, value = line.strip().partition("=")
            if not separator:
                continue
            if key == "out_time_ms":
                try:
                    out_time_seconds = int(value) / 1_000_000
                    fraction = min(1.0, max(0.0, out_time_seconds / max(duration, 0.001)))
                    if fraction - last_fraction >= 0.05:
                        progress(fraction)
                        last_fraction = fraction
                except ValueError:
                    continue
        stderr = process.stderr.read() if process.stderr else ""
        return_code = process.wait()
        if return_code:
            raise ProjectExportError(stderr.strip() or f"FFmpeg exited with code {return_code}.")
        progress(1.0)

    def _probe_duration(self, video_path: Path) -> float:
        command = [
            self.settings.ffprobe_binary,
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "json",
            str(video_path),
        ]
        try:
            completed = subprocess.run(command, check=True, capture_output=True, text=True)
            duration = float(json.loads(completed.stdout)["format"]["duration"])
        except FileNotFoundError as exc:
            raise ProjectExportError("ffprobe was not found. Install FFmpeg and add it to PATH.") from exc
        except (subprocess.CalledProcessError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ProjectExportError("Could not determine the source video's duration.") from exc
        if not math.isfinite(duration) or duration <= 0:
            raise ProjectExportError("The source video's duration is invalid.")
        return duration

    def _generated_path(self, project_id: str, filename: str) -> Path:
        try:
            return self.storage.generated_dialogue_audio_file(project_id, filename)
        except ValueError:
            return Path("__missing_generated_voice__")

    @staticmethod
    def _finite_float(value: Any, default: float) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return default
        return number if math.isfinite(number) else default

    @staticmethod
    def _media_url(project_id: str, folder: str, filename: str) -> str:
        return f"/media/results/{project_id}/{folder}/{filename}"
