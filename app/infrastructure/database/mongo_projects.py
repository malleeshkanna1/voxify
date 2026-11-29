from datetime import datetime, timezone
from typing import Any

from pymongo.collection import Collection
from pymongo.database import Database

from app.features.voices.schemas import ProjectVoice, VoiceInfo

RECENT_VOICE_LIMIT = 10


class ProjectHasActiveJobsError(RuntimeError):
    """Raised when a project still has a video processing job in flight."""


class MongoProjectRepository:
    """Stores one video project per project_id and recently used voices."""

    def __init__(self, database: Database, video_jobs: Collection, dialogues: Collection, progress_events: Collection):
        self.projects = database["projects"]
        self.video_jobs = video_jobs
        self.dialogues = dialogues
        self.progress_events = progress_events
        self.exports = database[f"{video_jobs.name}_exports"]
        self.export_progress = database[f"{video_jobs.name}_export_progress"]
        self._migrate_legacy_projects()
        if "name_key_1" in self.projects.index_information():
            self.projects.drop_index("name_key_1")
        self.projects.update_many({}, {"$unset": {"name_key": ""}})
        self.projects.create_index("project_id", unique=True)
        self.video_jobs.create_index("project_id", unique=True)
        self.dialogues.create_index([("project_id", 1), ("sequence", 1)], unique=True)
        self.dialogues.create_index("emotion")
        self.progress_events.create_index([("project_id", 1), ("sequence", 1)], unique=True)

    def create_project(self, project_id: str, project_name: str) -> str:
        name = project_name.strip()
        if not name:
            raise ValueError("project_name cannot be empty.")
        now = datetime.now(timezone.utc)
        self.projects.insert_one({
            "_id": project_id, "project_id": project_id, "project_name": name,
            "recent_used_voices": [], "status": "active", "created_at": now, "updated_at": now,
        })
        return name

    def begin_delete_project(self, project_id: str) -> str | None:
        project = self.projects.find_one({"project_id": project_id})
        if not project:
            return None
        if self.video_jobs.find_one({"project_id": project_id, "status": {"$in": ["queued", "processing"]}}, {"_id": 1}):
            raise ProjectHasActiveJobsError("This project has queued or processing work. Delete it after all jobs finish.")
        if self.exports.find_one({"project_id": project_id, "status": {"$in": ["queued", "processing"]}}, {"_id": 1}):
            raise ProjectHasActiveJobsError("This project has queued or processing work. Delete it after all jobs finish.")
        self.projects.update_one({"project_id": project_id}, {"$set": {"status": "deleting", "updated_at": datetime.now(timezone.utc)}})
        return project.get("project_name", "")

    def finish_delete_project(self, project_id: str) -> dict[str, int]:
        deleted_dialogues = self.dialogues.delete_many({"project_id": project_id}).deleted_count
        deleted_progress = self.progress_events.delete_many({"project_id": project_id}).deleted_count
        deleted_exports = self.exports.delete_many({"project_id": project_id}).deleted_count
        deleted_export_progress = self.export_progress.delete_many({"project_id": project_id}).deleted_count
        deleted_jobs = self.video_jobs.delete_many({"project_id": project_id}).deleted_count
        deleted_projects = self.projects.delete_one({"project_id": project_id, "status": "deleting"}).deleted_count
        return {
            "video_records": deleted_jobs,
            "dialogues": deleted_dialogues,
            "progress_events": deleted_progress,
            "exports": deleted_exports,
            "export_progress_events": deleted_export_progress,
            "projects": deleted_projects,
        }

    def get_project_name(self, project_id: str) -> str | None:
        project = self.projects.find_one({"project_id": project_id, "status": {"$ne": "deleting"}}, {"project_name": 1})
        return project.get("project_name") if project else None

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        return self.projects.find_one(
            {"project_id": project_id, "status": {"$ne": "deleting"}},
            {"_id": 0},
        )

    def list_projects(self, offset: int = 0, limit: int = 50) -> list[dict[str, Any]]:
        result = []
        projects = self.projects.find({"status": {"$ne": "deleting"}}, {"_id": 0}).sort("created_at", -1).skip(offset).limit(limit)
        for project in projects:
            job = self.video_jobs.find_one({"project_id": project["project_id"]}, {"_id": 0}) or {}
            event = job.get("progress") or {}
            status = job.get("status", project.get("status", "active"))
            result.append({
                "project_id": project["project_id"],
                "project_name": project.get("project_name", ""),
                "thumbnail_file": job.get("thumbnail_file"),
                "source_language": job.get("source_language") or job.get("detected_language"),
                "target_language": job.get("target_language"),
                "status": status,
                "progress": [{
                    "stage": event.get("stage"), "progress": event.get("progress", 0),
                    "status": status, "message": event.get("message"),
                    "created_at": event.get("created_at") or job.get("updated_at"),
                }] if job else [],
                "created_at": project.get("created_at") or project.get("updated_at") or datetime.now(timezone.utc),
            })
        return result

    def save_recent_voice(self, project_id: str, voice: VoiceInfo) -> ProjectVoice:
        project = self.projects.find_one({"project_id": project_id, "status": {"$ne": "deleting"}})
        if not project:
            raise ValueError("project_id was not found.")
        now = datetime.now(timezone.utc)
        data = {**voice.model_dump(mode="python"), "last_used_at": now}
        self.projects.update_one({"project_id": project_id}, {"$pull": {"recent_used_voices": {"voice_id": voice.voice_id}}})
        self.projects.update_one({"project_id": project_id}, {"$push": {"recent_used_voices": {"$each": [data], "$position": 0, "$slice": RECENT_VOICE_LIMIT}}, "$set": {"updated_at": now}})
        return ProjectVoice.model_validate(data)

    def list_recent_voices(self, project_id: str, limit: int = RECENT_VOICE_LIMIT) -> list[ProjectVoice]:
        project = self.projects.find_one({"project_id": project_id, "status": {"$ne": "deleting"}}, {"recent_used_voices": {"$slice": max(1, min(limit, RECENT_VOICE_LIMIT))}})
        return [ProjectVoice.model_validate(v) for v in project.get("recent_used_voices", [])] if project else []

    def get_voice_name_map(self, project_id: str) -> dict[str, str]:
        project = self.projects.find_one(
            {"project_id": project_id, "status": {"$ne": "deleting"}},
            {"recent_used_voices": 1},
        )
        if not project:
            return {}
        return {
            voice["voice_id"]: voice["name"]
            for voice in project.get("recent_used_voices", [])
            if isinstance(voice.get("voice_id"), str)
            and isinstance(voice.get("name"), str)
        }

    def _migrate_legacy_projects(self) -> None:
        """Use each legacy video_id as its project_id and preserve project voice history."""
        legacy_projects = {str(p.get("project_id") or p.get("_id")): p for p in self.projects.find({})}
        # Remove legacy indexes that would conflict while IDs and keys are migrated.
        for collection in (self.dialogues, self.progress_events):
            for name, info in collection.index_information().items():
                if name != "_id_" and any(key == "video_id" for key, _ in info.get("key", [])):
                    collection.drop_index(name)
        for job in list(self.video_jobs.find({"video_id": {"$exists": True}})):
            old_video_id = str(job["video_id"])
            old_project_id = str(job.get("project_id") or "")
            project = legacy_projects.get(old_project_id, {})
            project_name = job.get("project_name") or project.get("project_name") or "Video project"
            now = datetime.now(timezone.utc)
            self.projects.update_one(
                {"project_id": old_video_id},
                {"$setOnInsert": {
                    "_id": old_video_id, "project_id": old_video_id, "project_name": project_name,
                    "recent_used_voices": project.get("recent_used_voices", []), "status": "active",
                    "created_at": job.get("created_at", now), "updated_at": now,
                }},
                upsert=True,
            )
            self.video_jobs.update_one({"_id": job["_id"]}, {"$set": {"project_id": old_video_id}, "$unset": {"video_id": ""}})
            self.dialogues.update_many({"video_id": old_video_id}, {"$set": {"project_id": old_video_id}, "$unset": {"video_id": ""}})
            self.progress_events.update_many({"video_id": old_video_id}, {"$set": {"project_id": old_video_id}, "$unset": {"video_id": ""}})
        # Legacy project docs represented shared/name-based groups; remove them once
        # their voice history has been copied to each migrated video project.
        for project in self.projects.find({"project_id": {"$exists": True}}):
            if str(project.get("project_id")) not in {str(j.get("project_id")) for j in self.video_jobs.find({}, {"project_id": 1})}:
                self.projects.delete_one({"_id": project["_id"]})
        # Migrate earlier jobs that had only a project_name and no video_id.
        for job in self.video_jobs.find({"project_id": {"$exists": False}}):
            project_id = str(job.get("_id"))
            name = str(job.get("project_name") or "Video project")
            self.projects.update_one({"project_id": project_id}, {"$setOnInsert": {"_id": project_id, "project_id": project_id, "project_name": name, "recent_used_voices": [], "status": "active", "created_at": job.get("created_at", datetime.now(timezone.utc))}}, upsert=True)
            self.video_jobs.update_one({"_id": job["_id"]}, {"$set": {"project_id": project_id}})
        # Migrate child docs that already had the canonical id but retained the old field.
        for collection in (self.dialogues, self.progress_events):
            collection.update_many({"video_id": {"$exists": True}, "project_id": {"$exists": False}}, [{"$set": {"project_id": "$video_id"}}, {"$unset": "video_id"}])
            # These rows came from the broken null-video_id index and cannot be
            # assigned safely to a project. Remove them before adding unique keys.
            collection.delete_many({"project_id": {"$exists": False}, "video_id": None})
