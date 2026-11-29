from datetime import datetime, timezone
from typing import Any

from app.infrastructure.database.mongo import MongoVideoRepository
from app.infrastructure.database.mongo_exports import MongoExportRepository
from app.infrastructure.database.mongo_projects import MongoProjectRepository


class ProjectDetailsService:
    def __init__(
        self,
        project_repository: MongoProjectRepository,
        video_repository: MongoVideoRepository,
        export_repository: MongoExportRepository,
    ):
        self.project_repository = project_repository
        self.video_repository = video_repository
        self.export_repository = export_repository

    def get(self, project_id: str) -> dict[str, Any] | None:
        project = self.project_repository.get_project(project_id)
        if project is None:
            return None
        job = self.video_repository.get_project_job(project_id) or {}
        progress_event = job.get("progress") or {}
        status = job.get("status", project.get("status", "active"))
        dialogue_count = self.video_repository.dialogues.count_documents(
            {"project_id": project_id}
        )
        exports = []
        for record in self.export_repository.list_completed_project_exports(project_id):
            result = record.get("result") or {}
            exports.append({
                "export_id": record["export_id"],
                "export_type": record["export_type"],
                "created_at": record.get("created_at") or datetime.now(timezone.utc),
                "audio_url": record.get("audio_url") or result.get("audio_url"),
                "video_url": record.get("video_url") or result.get("video_url"),
                "audio_type": record.get("audio_type") or result.get("audio_type"),
            })
        return {
            "project_id": project_id,
            "project_name": project.get("project_name", ""),
            "thumbnail_file": job.get("thumbnail_file"),
            "video_file": job.get("video_file"),
            "source_srt_file": job.get("source_srt_file"),
            "localized_srt_file": job.get("localized_srt_file"),
            "source_file": job.get("source_file"),
            "no_vocals_file": job.get("no_vocals_file"),
            "source_language": job.get("source_language") or job.get("detected_language"),
            "detected_language": job.get("detected_language"),
            "target_language": job.get("target_language"),
            "speaking_style": job.get("speaking_style"),
            "subtitle_source": job.get("subtitle_source"),
            "tts_model": job.get("tts_model"),
            "status": status,
            "progress": {
                "stage": progress_event.get("stage"),
                "progress": progress_event.get("progress", 0),
                "status": status,
                "message": progress_event.get("message"),
                "created_at": progress_event.get("created_at") or job.get("updated_at"),
            } if job else None,
            "transcript_count": dialogue_count,
            "exports": exports,
            "created_at": project.get("created_at") or project.get("updated_at") or datetime.now(timezone.utc),
        }
