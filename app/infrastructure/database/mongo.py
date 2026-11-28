import logging
from datetime import datetime, timezone
from typing import Any

from pymongo import MongoClient, UpdateOne
from pymongo.errors import DuplicateKeyError

from app.core.config import Settings

logger = logging.getLogger(__name__)


class MongoVideoRepository:
    """Persists video jobs, dialogue rows, and progress events separately."""

    def __init__(self, settings: Settings):
        self.client = MongoClient(
            settings.mongodb_uri.get_secret_value(),
            serverSelectionTimeoutMS=5000,
        )
        database = self.client[settings.mongodb_database]
        self.jobs = database[settings.mongodb_collection]
        self.dialogues = database[f"{settings.mongodb_collection}_dialogues"]
        self.progress_events = database[f"{settings.mongodb_collection}_progress"]

        self.dialogues.create_index(
            [("video_id", 1), ("sequence", 1)], unique=True
        )
        self.dialogues.create_index([("video_id", 1), ("start", 1)])
        self.progress_events.create_index(
            [("video_id", 1), ("sequence", 1)], unique=True
        )
        self.migrate_embedded_data()

    def create_job(
        self,
        video_id: str,
        progress_event: dict[str, Any],
        metadata: dict[str, Any] | None = None,
    ) -> None:
        now = datetime.now(timezone.utc)
        try:
            self.jobs.insert_one(
                {
                    "_id": video_id,
                    "video_id": video_id,
                    "status": "processing",
                    "progress": progress_event,
                    **(metadata or {}),
                    "created_at": now,
                    "updated_at": now,
                }
            )
        except DuplicateKeyError as exc:
            raise ValueError("This video_id has already been used.") from exc
        self.progress_events.insert_one(progress_event)

    def append_progress(self, video_id: str, event: dict[str, Any]) -> None:
        self.progress_events.update_one(
            {"video_id": video_id, "sequence": event["sequence"]},
            {"$setOnInsert": event},
            upsert=True,
        )
        self.jobs.update_one(
            {"_id": video_id},
            {
                "$set": {
                    "progress": event,
                    "status": event.get("status", "processing"),
                    "updated_at": datetime.now(timezone.utc),
                }
            },
        )

    def complete_job(
        self,
        video_id: str,
        document: dict[str, Any],
        completion_event: dict[str, Any],
    ) -> None:
        job_document = dict(document)
        dialogue_documents = job_document.pop("dialogues", [])
        self._upsert_dialogues(video_id, dialogue_documents)
        self.progress_events.update_one(
            {"video_id": video_id, "sequence": completion_event["sequence"]},
            {"$setOnInsert": completion_event},
            upsert=True,
        )
        self.jobs.update_one(
            {"_id": video_id},
            {
                "$set": {
                    **job_document,
                    "status": "completed",
                    "progress": completion_event,
                    "updated_at": datetime.now(timezone.utc),
                }
            },
        )

    def fail_job(
        self,
        video_id: str,
        message: str,
        failure_event: dict[str, Any],
    ) -> None:
        self.progress_events.update_one(
            {"video_id": video_id, "sequence": failure_event["sequence"]},
            {"$setOnInsert": failure_event},
            upsert=True,
        )
        self.jobs.update_one(
            {"_id": video_id},
            {
                "$set": {
                    "status": "failed",
                    "progress": failure_event,
                    "error": message,
                    "updated_at": datetime.now(timezone.utc),
                }
            },
        )

    def progress_since(self, video_id: str, sequence: int) -> dict[str, Any] | None:
        job = self.jobs.find_one({"_id": video_id}, {"status": 1})
        if not job:
            return None
        events = list(
            self.progress_events.find(
                {"video_id": video_id, "sequence": {"$gt": sequence}},
                {"_id": 0},
            ).sort("sequence", 1)
        )
        return {"status": job.get("status"), "events": events}

    def migrate_embedded_data(self) -> None:
        """Move legacy embedded arrays into their collections, then unset them."""
        migrated = 0
        for job in self.jobs.find(
            {"$or": [{"dialogues": {"$exists": True}}, {"progress_events": {"$exists": True}}]},
            {"_id": 1, "video_id": 1, "dialogues": 1, "progress_events": 1},
        ):
            video_id = job.get("video_id", str(job["_id"]))
            self._upsert_dialogues(video_id, job.get("dialogues", []))
            self._upsert_progress_events(job.get("progress_events", []))
            self.jobs.update_one(
                {"_id": job["_id"]},
                {"$unset": {"dialogues": "", "progress_events": ""}},
            )
            migrated += 1
        if migrated:
            logger.info("Migrated embedded MongoDB data for %d video jobs", migrated)

    def _upsert_dialogues(
        self,
        video_id: str,
        dialogue_documents: list[dict[str, Any]],
    ) -> None:
        if not dialogue_documents:
            return
        self.dialogues.bulk_write(
            [
                UpdateOne(
                    {"video_id": video_id, "sequence": sequence},
                    {
                        "$setOnInsert": {
                            "video_id": video_id,
                            "sequence": sequence,
                            **dialogue,
                        }
                    },
                    upsert=True,
                )
                for sequence, dialogue in enumerate(dialogue_documents)
            ],
            ordered=False,
        )

    def _upsert_progress_events(self, events: list[dict[str, Any]]) -> None:
        if not events:
            return
        self.progress_events.bulk_write(
            [
                UpdateOne(
                    {"video_id": event["video_id"], "sequence": event["sequence"]},
                    {"$setOnInsert": event},
                    upsert=True,
                )
                for event in events
            ],
            ordered=False,
        )

    def close(self) -> None:
        self.client.close()
