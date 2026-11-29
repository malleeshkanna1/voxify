from datetime import datetime, timezone
from typing import Any

from pymongo import MongoClient

from app.core.config import Settings


class MongoExportRepository:
    """Stores export jobs and their WebSocket progress events."""

    def __init__(self, client: MongoClient, settings: Settings):
        database = client[settings.mongodb_database]
        self.exports = database[f"{settings.mongodb_collection}_exports"]
        self.events = database[f"{settings.mongodb_collection}_export_progress"]
        self.exports.create_index([("project_id", 1), ("created_at", -1)])
        self.events.create_index([("export_id", 1), ("sequence", 1)], unique=True)

    def create_export(
        self,
        export_id: str,
        project_id: str,
        export_type: str,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        event = self._event(
            export_id,
            project_id,
            sequence=0,
            stage="queued",
            progress=0,
            status="queued",
            message="Export has been queued.",
        )
        self.exports.insert_one({
            "_id": export_id,
            "export_id": export_id,
            "project_id": project_id,
            "export_type": export_type,
            "status": "queued",
            "progress": event,
            "created_at": now,
            "updated_at": now,
        })
        self.events.insert_one(event)
        return event

    def append_event(self, event: dict[str, Any]) -> None:
        self.events.update_one(
            {"export_id": event["export_id"], "sequence": event["sequence"]},
            {"$setOnInsert": event},
            upsert=True,
        )
        self.exports.update_one(
            {"_id": event["export_id"]},
            {"$set": {
                "status": event["status"],
                "progress": event,
                "updated_at": datetime.now(timezone.utc),
                **({"result": event["result"]} if event.get("result") else {}),
                **({"audio_url": event["result"].get("audio_url")} if event.get("result") else {}),
                **({"video_url": event["result"].get("video_url")} if event.get("result") else {}),
                **({"audio_type": event["result"].get("audio_type")} if event.get("result") else {}),
                **({"error": event["error"]} if event.get("error") else {}),
            }},
        )

    def progress_since(self, export_id: str, sequence: int) -> dict[str, Any] | None:
        export = self.exports.find_one({"_id": export_id}, {"status": 1})
        if not export:
            return None
        events = list(
            self.events.find(
                {"export_id": export_id, "sequence": {"$gt": sequence}},
                {"_id": 0},
            ).sort("sequence", 1)
        )
        return {"status": export.get("status"), "events": events}

    def list_completed_project_exports(self, project_id: str) -> list[dict[str, Any]]:
        return list(
            self.exports.find(
                {"project_id": project_id, "status": "completed"},
                {
                    "_id": 0,
                    "export_id": 1,
                    "export_type": 1,
                    "created_at": 1,
                    "result": 1,
                    "audio_url": 1,
                    "video_url": 1,
                    "audio_type": 1,
                },
            ).sort("created_at", -1)
        )

    def delete_previous_project_exports(
        self,
        project_id: str,
        keep_export_id: str,
    ) -> list[str]:
        """Remove older finished export jobs and their progress history."""
        old_exports = list(self.exports.find(
            {
                "project_id": project_id,
                "export_id": {"$ne": keep_export_id},
                "status": {"$in": ["completed", "failed"]},
            },
            {"_id": 0, "export_id": 1},
        ))
        export_ids = [record["export_id"] for record in old_exports]
        if export_ids:
            self.events.delete_many({"export_id": {"$in": export_ids}})
            self.exports.delete_many({"export_id": {"$in": export_ids}})
        return export_ids

    @staticmethod
    def _event(
        export_id: str,
        project_id: str,
        sequence: int,
        stage: str,
        progress: int,
        status: str,
        message: str,
        **extra: Any,
    ) -> dict[str, Any]:
        return {
            "export_id": export_id,
            "project_id": project_id,
            "sequence": sequence,
            "stage": stage,
            "progress": progress,
            "status": status,
            "message": message,
            "created_at": datetime.now(timezone.utc).isoformat(),
            **extra,
        }

    def make_event(
        self,
        export_id: str,
        project_id: str,
        sequence: int,
        stage: str,
        progress: int,
        status: str,
        message: str,
        **extra: Any,
    ) -> dict[str, Any]:
        return self._event(
            export_id,
            project_id,
            sequence,
            stage,
            progress,
            status,
            message,
            **extra,
        )
