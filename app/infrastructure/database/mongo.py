import logging
from datetime import datetime, timezone
from typing import Any

from pymongo import MongoClient, UpdateOne
from pymongo.errors import DuplicateKeyError
from bson import ObjectId
from bson.errors import InvalidId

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

        # Old releases indexed progress by video_id. New records intentionally
        # have no video_id, so that unique index treats every sequence-0 event
        # as the same {video_id: null, sequence: 0} value.
        self._drop_legacy_video_id_indexes()
        self.jobs.create_index([("project_id", 1), ("status", 1)])
        self.migrate_embedded_data()

    def _drop_legacy_video_id_indexes(self) -> None:
        for collection in (self.jobs, self.dialogues, self.progress_events):
            for index_name, index in collection.index_information().items():
                keys = index.get("key", [])
                if index_name != "_id_" and any(key == "video_id" for key, _ in keys):
                    collection.drop_index(index_name)
                    logger.info(
                        "Dropped legacy MongoDB index %s from %s",
                        index_name,
                        collection.name,
                    )

    def create_job(
        self,
        project_id: str,
        progress_event: dict[str, Any],
        metadata: dict[str, Any] | None = None,
    ) -> None:
        now = datetime.now(timezone.utc)
        try:
            self.jobs.insert_one(
                {
                    "_id": project_id,
                    "project_id": project_id,
                    "status": "queued",
                    "progress": progress_event,
                    **(metadata or {}),
                    "created_at": now,
                    "updated_at": now,
                }
            )
        except DuplicateKeyError as exc:
            raise ValueError("This project_id has already been used.") from exc
        self.progress_events.update_one(
            {
                "project_id": project_id,
                "sequence": progress_event["sequence"],
            },
            {"$setOnInsert": progress_event},
            upsert=True,
        )

    def append_progress(self, project_id: str, event: dict[str, Any]) -> None:
        self.progress_events.update_one(
            {"project_id": project_id, "sequence": event["sequence"]},
            {"$setOnInsert": event},
            upsert=True,
        )
        self.jobs.update_one(
            {"_id": project_id},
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
        project_id: str,
        document: dict[str, Any],
        completion_event: dict[str, Any],
    ) -> None:
        job_document = dict(document)
        dialogue_documents = job_document.pop("dialogues", [])
        self._upsert_dialogues(project_id, dialogue_documents)
        self.progress_events.update_one(
            {"project_id": project_id, "sequence": completion_event["sequence"]},
            {"$setOnInsert": completion_event},
            upsert=True,
        )
        self.jobs.update_one(
            {"_id": project_id},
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
        project_id: str,
        message: str,
        failure_event: dict[str, Any],
    ) -> None:
        self.progress_events.update_one(
            {"project_id": project_id, "sequence": failure_event["sequence"]},
            {"$setOnInsert": failure_event},
            upsert=True,
        )
        self.jobs.update_one(
            {"_id": project_id},
            {
                "$set": {
                    "status": "failed",
                    "progress": failure_event,
                    "error": message,
                    "updated_at": datetime.now(timezone.utc),
                }
            },
        )

    def progress_since(self, project_id: str, sequence: int) -> dict[str, Any] | None:
        job = self.jobs.find_one({"_id": project_id}, {"status": 1})
        if not job:
            return None
        events = list(
            self.progress_events.find(
                {"project_id": project_id, "sequence": {"$gt": sequence}},
                {"_id": 0},
            ).sort("sequence", 1)
        )
        return {"status": job.get("status"), "events": events}

    def get_project_job(self, project_id: str) -> dict[str, Any] | None:
        return self.jobs.find_one(
            {"_id": project_id},
            {"_id": 0},
        )

    def get_project_dialogues(self, project_id: str) -> list[dict[str, Any]]:
        return list(
            self.dialogues.find(
                {"project_id": project_id},
            ).sort("sequence", 1)
        )

    def list_distinct_dialogue_emotions(self) -> list[str]:
        values = self.dialogues.distinct("emotion")
        return [value for value in values if isinstance(value, str)]

    def update_dialogue(
        self,
        project_id: str,
        transcript_id: str,
        updates: dict[str, Any],
    ) -> bool:
        if not updates:
            return False
        try:
            document_id: Any = ObjectId(transcript_id)
        except InvalidId:
            document_id = transcript_id
        result = self.dialogues.update_one(
            {"project_id": project_id, "_id": document_id},
            {"$set": updates},
        )
        return result.matched_count > 0

    def get_dialogue(self, project_id: str, transcript_id: str) -> dict[str, Any] | None:
        try:
            document_id: Any = ObjectId(transcript_id)
        except InvalidId:
            return None
        return self.dialogues.find_one(
            {"project_id": project_id, "_id": document_id},
        )

    def migrate_embedded_data(self) -> None:
        """Move legacy embedded arrays into their collections, then unset them."""
        migrated = 0
        for job in self.jobs.find(
            {"$or": [{"dialogues": {"$exists": True}}, {"progress_events": {"$exists": True}}]},
            {"_id": 1, "video_id": 1, "dialogues": 1, "progress_events": 1},
        ):
            legacy_id = str(job.get("video_id") or job.get("project_id") or job["_id"])
            self._upsert_legacy_dialogues(legacy_id, job.get("dialogues", []))
            self._upsert_legacy_progress(job.get("progress_events", []), legacy_id)
            self.jobs.update_one(
                {"_id": job["_id"]},
                {"$unset": {"dialogues": "", "progress_events": ""}},
            )
            migrated += 1
        if migrated:
            logger.info("Migrated embedded MongoDB data for %d project jobs", migrated)

    def _upsert_dialogues(
        self,
        project_id: str,
        dialogue_documents: list[dict[str, Any]],
    ) -> None:
        if not dialogue_documents:
            return
        self.dialogues.bulk_write(
            [
                UpdateOne(
                    {"project_id": project_id, "sequence": sequence},
                    {
                        "$setOnInsert": {
                            "project_id": project_id,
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

    def _upsert_legacy_dialogues(
        self,
        legacy_id: str,
        dialogue_documents: list[dict[str, Any]],
    ) -> None:
        if not dialogue_documents:
            return
        self.dialogues.bulk_write(
            [
                UpdateOne(
                    {"video_id": legacy_id, "sequence": sequence},
                    {"$setOnInsert": {"video_id": legacy_id, "sequence": sequence, **dialogue}},
                    upsert=True,
                )
                for sequence, dialogue in enumerate(dialogue_documents)
            ],
            ordered=False,
        )

    def _upsert_legacy_progress(
        self,
        events: list[dict[str, Any]],
        legacy_id: str,
    ) -> None:
        if not events:
            return
        self.progress_events.bulk_write(
            [
                UpdateOne(
                    {
                        "video_id": event.get("video_id", legacy_id),
                        "sequence": event["sequence"],
                    },
                    {
                        "$setOnInsert": {
                            **event,
                            "video_id": event.get("video_id", legacy_id),
                        }
                    },
                    upsert=True,
                )
                for event in events
            ],
            ordered=False,
        )

    def close(self) -> None:
        self.client.close()
