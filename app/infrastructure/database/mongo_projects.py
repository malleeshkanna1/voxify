import re
import uuid
from datetime import datetime, timezone
from typing import Any

from pymongo.database import Collection, Database

from app.features.voices.schemas import ProjectVoice, VoiceInfo

RECENT_VOICE_LIMIT = 10


class MongoProjectRepository:
    """Stores project records and recently used voices by stable project ID."""

    def __init__(self, database: Database, video_jobs: Collection):
        self.projects = database["projects"]
        self.video_jobs = video_jobs
        self._migrate_legacy_projects()
        self.projects.create_index("project_id", unique=True)

    def get_or_create_project(
        self,
        project_name: str,
        project_id: str | None = None,
    ) -> tuple[str, str]:
        name = project_name.strip()
        if not name:
            raise ValueError("project_name cannot be empty.")

        if project_id:
            project = self.projects.find_one({"project_id": project_id})
            if not project:
                raise ValueError("project_id was not found.")
            existing_name = project["project_name"]
            if name.casefold() != existing_name.casefold():
                raise ValueError("project_name does not match the supplied project_id.")
            return project_id, existing_name

        new_project_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)
        self.projects.insert_one(
            {
                "_id": new_project_id,
                "project_id": new_project_id,
                "project_name": name,
                "recent_used_voices": [],
                "created_at": now,
                "updated_at": now,
            }
        )
        return new_project_id, name

    def get_project_name(self, project_id: str) -> str | None:
        project = self.projects.find_one(
            {"project_id": project_id},
            {"project_name": 1},
        )
        return project.get("project_name") if project else None

    def save_recent_voice(self, project_id: str, voice: VoiceInfo) -> ProjectVoice:
        project = self.projects.find_one(
            {"project_id": project_id},
            {"project_name": 1},
        )
        if not project:
            raise ValueError("project_id was not found.")

        now = datetime.now(timezone.utc)
        voice_data: dict[str, Any] = {
            **voice.model_dump(mode="python"),
            "last_used_at": now,
        }
        self.projects.update_one(
            {"project_id": project_id},
            {
                "$pull": {"recent_used_voices": {"voice_id": voice.voice_id}},
                "$set": {"updated_at": now},
            },
        )
        self.projects.update_one(
            {"project_id": project_id},
            {
                "$push": {
                    "recent_used_voices": {
                        "$each": [voice_data],
                        "$position": 0,
                        "$slice": RECENT_VOICE_LIMIT,
                    }
                },
                "$set": {"updated_at": now},
            },
        )
        return ProjectVoice.model_validate(voice_data)

    def list_recent_voices(
        self,
        project_id: str,
        limit: int = RECENT_VOICE_LIMIT,
    ) -> list[ProjectVoice]:
        project = self.projects.find_one(
            {"project_id": project_id},
            {"recent_used_voices": {"$slice": max(1, min(limit, RECENT_VOICE_LIMIT))}},
        )
        if not project:
            return []
        return [
            ProjectVoice.model_validate(voice)
            for voice in project.get("recent_used_voices", [])
        ]

    def _migrate_legacy_projects(self) -> None:
        now = datetime.now(timezone.utc)
        project_ids_by_name: dict[str, str] = {}

        for project in self.projects.find({"project_id": {"$exists": False}}):
            name = str(project.get("project_name") or project.get("_id") or "").strip()
            if not name:
                continue
            project_id = str(uuid.uuid4())
            self.projects.update_one(
                {"_id": project["_id"]},
                {"$set": {"project_id": project_id, "updated_at": now}},
            )
            project_ids_by_name[name.casefold()] = project_id

        for project in self.projects.find({"project_id": {"$exists": True}}):
            name = str(project.get("project_name") or "").strip()
            if name:
                project_ids_by_name[name.casefold()] = project["project_id"]

        for job in self.video_jobs.find(
            {"project_name": {"$exists": True}, "project_id": {"$exists": False}},
            {"project_name": 1},
        ):
            name = str(job.get("project_name") or "").strip()
            if not name:
                continue
            normalized_name = name.casefold()
            project_id = project_ids_by_name.get(normalized_name)
            if project_id is None:
                project_id = str(uuid.uuid4())
                self.projects.insert_one(
                    {
                        "_id": project_id,
                        "project_id": project_id,
                        "project_name": name,
                        "recent_used_voices": [],
                        "created_at": now,
                        "updated_at": now,
                    }
                )
                project_ids_by_name[normalized_name] = project_id

            self.video_jobs.update_many(
                {
                    "project_id": {"$exists": False},
                    "project_name": {
                        "$regex": f"^{re.escape(name)}$",
                        "$options": "i",
                    },
                },
                {"$set": {"project_id": project_id}},
            )
