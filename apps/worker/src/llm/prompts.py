from pathlib import Path

_PROMPTS_ROOT = Path(__file__).resolve().parent.parent / "prompts"


def load_prompt(name: str, version: str = "v1") -> str:
    path = _PROMPTS_ROOT / name / f"{version}.md"
    if not path.is_file():
        raise FileNotFoundError(f"Prompt not found: {name}/{version}.md")
    return path.read_text(encoding="utf-8")
