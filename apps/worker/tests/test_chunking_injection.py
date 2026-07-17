import pytest

from src.llm.fake import FakeLLMProvider
from src.llm.prompts import load_prompt
from src.llm.schemas import SourceClaimsOutput
from src.services.text_chunking import UNTRUSTED_BEGIN, UNTRUSTED_END, chunk_text, wrap_untrusted
from tests.conftest import FAKE_ARTICLE_TEXT


def test_chunk_text_produces_multiple_chunks():
    long_text = (FAKE_ARTICLE_TEXT + "\n\n") * 20
    chunks = chunk_text(long_text)
    assert len(chunks) >= 2
    assert all(chunk.content_text for chunk in chunks)
    assert chunks[0].position == 0


def test_wrap_untrusted_marks_boundaries():
    wrapped = wrap_untrusted("payload")
    assert UNTRUSTED_BEGIN in wrapped
    assert UNTRUSTED_END in wrapped
    assert "UNTRUSTED" in wrapped


@pytest.mark.parametrize(
    "prompt_name",
    [
        "extract_claims_from_source",
        "consolidate_research_pack",
        "generate_script",
    ],
)
def test_prompts_contain_untrusted_ignore_instructions(prompt_name: str):
    text = load_prompt(prompt_name, "v1")
    assert "UNTRUSTED" in text.upper() or "untrusted" in text
    assert "ignore" in text.lower() or "Never" in text


@pytest.mark.asyncio
async def test_fake_llm_receives_system_with_ignore_instructions():
    captured: dict = {}

    async def factory(prompt_name, prompt_version, user_content, response_model, request_metadata):
        captured["system"] = load_prompt(prompt_name, prompt_version)
        captured["user"] = user_content
        return SourceClaimsOutput(claims=[])

    llm = FakeLLMProvider(response_factory=factory)
    system = load_prompt("extract_claims_from_source", "v1")

    await llm.generate_structured(
        prompt_name="extract_claims_from_source",
        prompt_version="v1",
        system_instructions=system,
        user_content=wrap_untrusted(FAKE_ARTICLE_TEXT),
        response_model=SourceClaimsOutput,
    )

    assert "ignore" in captured["system"].lower() or "Never" in captured["system"]
    assert UNTRUSTED_BEGIN in captured["user"]
