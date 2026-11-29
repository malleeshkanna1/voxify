from contextlib import asynccontextmanager

import logfire
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api.dependencies import create_video_pipeline, get_file_storage
from app.api.routes import elevenlabs, emotions, exports, health, languages, media, projects, transcriptions, videos, voice_generation, voices
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.features.media.service import MediaAccessService
from app.features.videos.processing_queue import VideoProcessingQueue
from app.infrastructure.database.mongo import MongoVideoRepository
from app.infrastructure.database.mongo_exports import MongoExportRepository
from app.infrastructure.database.mongo_projects import MongoProjectRepository


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.app_name)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        repository = MongoVideoRepository(settings)
        storage = get_file_storage()
        application.state.mongo_repository = repository
        application.state.export_repository = MongoExportRepository(
            repository.client,
            settings,
        )
        application.state.project_repository = MongoProjectRepository(
            repository.client[settings.mongodb_database],
            video_jobs=repository.jobs,
            dialogues=repository.dialogues,
            progress_events=repository.progress_events,
        )
        application.state.media_service = MediaAccessService(repository, storage)
        pipeline = create_video_pipeline(
            settings=settings,
            storage=storage,
            repository=repository,
            project_repository=application.state.project_repository,
        )
        application.state.video_pipeline = pipeline
        processing_queue = VideoProcessingQueue(pipeline)
        processing_queue.start()
        application.state.video_processing_queue = processing_queue
        try:
            yield
        finally:
            try:
                await processing_queue.shutdown()
            finally:
                repository.close()

    application = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
        description=(
            "Upload a video, extract embedded subtitles or transcribe with Gemini, "
            "then localize the subtitles into a target language."
        ),
    )

    application.include_router(health.router)
    application.include_router(
        videos.router,
        prefix=settings.api_v1_prefix,
    )
    application.include_router(
        languages.router,
        prefix=settings.api_v1_prefix,
    )
    application.include_router(
        voices.router,
        prefix=settings.api_v1_prefix,
    )
    application.include_router(
        elevenlabs.router,
        prefix=settings.api_v1_prefix,
    )
    application.include_router(
        projects.router,
        prefix=settings.api_v1_prefix,
    )
    application.include_router(
        transcriptions.router,
        prefix=settings.api_v1_prefix,
    )
    application.include_router(
        emotions.router,
        prefix=settings.api_v1_prefix,
    )
    application.include_router(
        voice_generation.router,
        prefix=settings.api_v1_prefix,
    )
    application.include_router(
        exports.router,
        prefix=settings.api_v1_prefix,
    )
    application.include_router(
        media.router,
        prefix=settings.api_v1_prefix,
    )

    storage = get_file_storage()
    application.state.file_storage = storage
    application.mount(
        "/media",
        StaticFiles(directory=str(storage.root)),
        name="media",
    )
    logfire.instrument_fastapi(application)

    return application


app = create_app()
