"""Marco 2 corrective: OpenAI LLM provider initialization and settings."""

from unittest.mock import MagicMock

import pytest

from src.config import settings
from src.llm.openai_responses import OpenAILLMProvider


def test_settings_has_llm_retry_base_delay_seconds():
    assert hasattr(settings, "llm_retry_base_delay_seconds")
    assert settings.llm_retry_base_delay_seconds == 1.0


def test_openai_provider_instantiates_with_mock_client():
    mock_client = MagicMock()
    provider = OpenAILLMProvider(
        api_key="sk-test-key-not-in-repr",
        model="gpt-test",
        max_retries=1,
        retry_base_delay=0.5,
        client=mock_client,
    )
    assert provider._client is mock_client
    assert provider._model == "gpt-test"
    assert provider._max_retries == 1
    assert provider._retry_base_delay == 0.5


def test_openai_provider_repr_excludes_api_key():
    mock_client = MagicMock()
    provider = OpenAILLMProvider(
        api_key="sk-secret-should-not-appear",
        model="gpt-test",
        client=mock_client,
    )
    text = repr(provider)
    assert "sk-secret" not in text
    assert "api_key" not in text.lower()
    assert "gpt-test" in text


def test_openai_provider_requires_api_key():
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        OpenAILLMProvider(api_key="", model="gpt-test")
