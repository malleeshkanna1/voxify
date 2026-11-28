from functools import lru_cache
from pathlib import Path
from string import Template

PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"


@lru_cache(maxsize=None)
def load_prompt(name: str) -> str:
    prompt_path = PROMPTS_DIR / name
    if prompt_path.suffix != ".txt" or not prompt_path.is_file():
        raise FileNotFoundError(f"Prompt file was not found: {prompt_path}")
    return prompt_path.read_text(encoding="utf-8").strip()


def render_prompt(name: str, **values: str) -> str:
    return Template(load_prompt(name)).substitute(**values)
