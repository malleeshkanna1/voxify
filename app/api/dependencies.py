from functools import lru_cache

from fastapi import Request

from app.core.config import get_settings
from app.core.config import Settings
from app.features.videos.audio_separation import AudioSeparationService
from app.features.videos.inspection import VideoInspector
from app.features.videos.localization import SubtitleLocalizationService
from app.features.videos.pipeline import VideoPipeline
from app.features.videos.subtitle_extraction import SubtitleExtractor
from app.features.videos.thumbnail import VideoThumbnailService
from app.features.videos.transcription import GeminiTranscriptionService
from app.infrastructure.database.mongo import MongoVideoRepository
from app.infrastructure.database.mongo_projects import MongoProjectRepository
from app.infrastructure.storage.file_storage import FileStorage


@lru_cache
def get_file_storage() -> FileStorage:
    return FileStorage(get_settings())


def create_video_pipeline(
    settings: Settings,
    storage: FileStorage,
    repository: MongoVideoRepository,
    project_repository: MongoProjectRepository,
) -> VideoPipeline:
    return VideoPipeline(
        settings=settings,
        storage=storage,
        inspector=VideoInspector(settings),
        extractor=SubtitleExtractor(settings),
        transcriber=GeminiTranscriptionService(settings),
        localizer=SubtitleLocalizationService(settings),
        audio_separator=AudioSeparationService(settings),
        repository=repository,
        project_repository=project_repository,
        thumbnailer=VideoThumbnailService(settings),
    )


def get_video_pipeline(request: Request) -> VideoPipeline:
    return request.app.state.video_pipeline
