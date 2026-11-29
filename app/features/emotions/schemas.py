from pydantic import BaseModel


class EmotionOption(BaseModel):
    value: str
    label: str


class EmotionListResponse(BaseModel):
    emotions: list[EmotionOption]
    count: int
