import logging
from pathlib import Path
from typing import Callable

import srt
from pydantic import BaseModel, Field
from pydantic_ai import Agent
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.providers.google import GoogleProvider

from app.core.config import Settings
from app.shared.prompt_loader import load_prompt, render_prompt

logger = logging.getLogger(__name__)


class SubtitleTranslation(BaseModel):
    id: int = Field(description=load_prompt("subtitle_translation_id_field.txt"))
    text: str = Field(
        min_length=1,
        description=load_prompt("subtitle_translation_text_field.txt"),
    )


class SubtitleTranslationBatch(BaseModel):
    translations: list[SubtitleTranslation]


class SubtitleLocalizationService:
    """Localizes SRT dialogue with Gemini through Pydantic AI.

    The agent is created lazily and reused for subsequent batches.
    """

    def __init__(self, settings: Settings):
        self.settings = settings
        self._agent: Agent | None = None

    @property
    def agent(self) -> Agent:
        if self._agent is None:
            api_key = self.settings.gemini_api_key.get_secret_value()
            if not api_key:
                raise RuntimeError(
                    "GEMINI_API_KEY is missing. Add it to your .env file."
                )

            provider = GoogleProvider(api_key=api_key)
            model = GoogleModel(
                self.settings.gemini_model,
                provider=provider,
            )

            self._agent = Agent(
                model,
                output_type=SubtitleTranslationBatch,
                instructions=load_prompt("localization_instructions.txt"),
            )
        return self._agent

    def localize_file(
        self,
        source_srt: Path,
        output_srt: Path,
        target_language: str,
        speaking_style: str = "Local",
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> int:
        try:
            subtitles = list(srt.parse(source_srt.read_text(encoding="utf-8-sig")))
        except Exception as exc:
            raise RuntimeError(f"Unable to parse source SRT: {exc}") from exc

        if not subtitles:
            raise ValueError("No subtitle entries were found in the source SRT.")

        translated_texts: dict[int, str] = {}
        batch_size = 20
        total_batches = (len(subtitles) + batch_size - 1) // batch_size

        for batch_number, offset in enumerate(range(0, len(subtitles), batch_size), start=1):
            batch = subtitles[offset: offset + batch_size]
            payload = [
                {"id": index, "text": item.content}
                for index, item in enumerate(batch, start=offset + 1)
            ]
            translations = self._translate_batch(
                payload=payload,
                target_language=target_language,
                speaking_style=speaking_style,
            )
            translated_texts.update(translations)
            if progress_callback:
                progress_callback(batch_number, total_batches)

        localized = []
        for index, item in enumerate(subtitles, start=1):
            localized.append(
                srt.Subtitle(
                    index=item.index,
                    start=item.start,
                    end=item.end,
                    content=translated_texts[index],
                    proprietary=item.proprietary,
                )
            )

        output_srt.parent.mkdir(parents=True, exist_ok=True)
        output_srt.write_text(srt.compose(localized), encoding="utf-8")
        return len(localized)

    def _translate_batch(
        self,
        payload: list[dict],
        target_language: str,
        speaking_style: str,
    ) -> dict[int, str]:
        style_instruction = load_prompt(
            "speaking_style_local.txt"
            if speaking_style == "Local"
            else "speaking_style_pure.txt"
        )
        prompt = render_prompt(
            "subtitle_localization.txt",
            target_language=target_language,
            speaking_style_instruction=style_instruction,
            payload=repr(payload),
        )

        try:
            result = self.agent.run_sync(prompt)
            rows = result.output.translations
            translated = {
                row.id: row.text.strip()
                for row in rows
            }
        except Exception as exc:
            logger.exception("Pydantic AI subtitle localization failed")
            raise RuntimeError(f"Subtitle localization failed: {exc}") from exc

        expected_ids = {int(item["id"]) for item in payload}
        if set(translated) != expected_ids or any(not text for text in translated.values()):
            raise RuntimeError(
                "Gemini localization did not return exactly one non-empty translation per subtitle."
            )
        return translated
