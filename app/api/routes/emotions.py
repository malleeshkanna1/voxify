from fastapi import APIRouter, Request

from app.features.emotions.schemas import EmotionListResponse
from app.features.emotions.service import EmotionCatalogService

router = APIRouter(prefix="/emotions", tags=["emotions"])


@router.get("", response_model=EmotionListResponse, summary="List available emotions")
def list_emotions(request: Request) -> EmotionListResponse:
    repository = request.app.state.mongo_repository
    observed_emotions = repository.list_distinct_dialogue_emotions()
    emotions = EmotionCatalogService.list_emotions(observed_emotions)
    return EmotionListResponse(emotions=emotions, count=len(emotions))
