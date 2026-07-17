from ..config import settings
from .base import LLMProvider
from .fake import FakeLLMProvider
from .openai_responses import OpenAILLMProvider


def get_llm_provider() -> LLMProvider:
    if settings.llm_provider == "fake":
        return FakeLLMProvider()
    if settings.llm_provider == "openai":
        if not settings.openai_api_key or not settings.llm_model:
            raise RuntimeError("OpenAI disabled: OPENAI_API_KEY and LLM_MODEL required")
        return OpenAILLMProvider(
            api_key=settings.openai_api_key,
            model=settings.llm_model,
        )
    raise ValueError(f"Unknown LLM provider: {settings.llm_provider}")
