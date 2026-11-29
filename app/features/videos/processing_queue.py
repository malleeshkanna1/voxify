import asyncio
import logging

from app.features.videos.pipeline import PreparedVideoUpload, VideoPipeline

logger = logging.getLogger(__name__)


class VideoProcessingQueue:
    """Runs uploaded video jobs sequentially in FIFO order."""

    def __init__(self, pipeline: VideoPipeline):
        self.pipeline = pipeline
        self._queue: asyncio.Queue[PreparedVideoUpload | None] = asyncio.Queue()
        self._worker: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._run(), name="video-processing-queue")

    async def enqueue(self, upload: PreparedVideoUpload) -> None:
        if self._worker is None or self._worker.done():
            raise RuntimeError("The video processing queue is not running.")
        await self._queue.put(upload)
        logger.info(
            "Queued video processing project_id=%s queue_size=%d",
            upload.project_id,
            self._queue.qsize(),
        )

    async def shutdown(self) -> None:
        if self._worker is None:
            return
        # Drain queued uploads before closing MongoDB; processing remains single-worker.
        await self._queue.join()
        await self._queue.put(None)
        await self._worker
        self._worker = None

    async def _run(self) -> None:
        while True:
            upload = await self._queue.get()
            try:
                if upload is None:
                    return
                logger.info("Starting queued video processing project_id=%s", upload.project_id)
                await asyncio.to_thread(self.pipeline.process_saved_upload, upload)
            except Exception:
                logger.exception(
                    "Queued video processing crashed project_id=%s",
                    getattr(upload, "project_id", "unknown"),
                )
            finally:
                self._queue.task_done()
