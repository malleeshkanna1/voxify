from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

import logfire

from app.api.dependencies import create_video_pipeline, get_file_storage
from app.api.routes import health, languages, videos
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.infrastructure.database.mongo import MongoVideoRepository


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.app_name)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        repository = MongoVideoRepository(settings)
        application.state.mongo_repository = repository
        application.state.video_pipeline = create_video_pipeline(
            settings=settings,
            storage=get_file_storage(),
            repository=repository,
        )
        try:
            yield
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

    storage = get_file_storage()
    application.mount(
        "/media",
        StaticFiles(directory=str(storage.root)),
        name="media",
    )
    logfire.instrument_fastapi(application)

    return application


app = create_app()
