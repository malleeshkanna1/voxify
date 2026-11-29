from pydantic import BaseModel, Field


class ElevenLabsUsageResponse(BaseModel):
    tier: str
    characters_used: int = Field(ge=0)
    characters_available: int = Field(ge=0)
    character_limit: int = Field(ge=0)
    percentage_used: float = Field(ge=0, le=100)
    percentage_available: float = Field(ge=0, le=100)

