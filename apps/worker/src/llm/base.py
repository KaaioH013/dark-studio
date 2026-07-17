from dataclasses import dataclass
from typing import Generic, Protocol, TypeVar

T = TypeVar("T")


@dataclass
class LLMUsage:
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int = 0


@dataclass
class LLMResult(Generic[T]):
    data: T
    usage: LLMUsage
    estimated_cost_usd: float
    actual_cost_usd: float
    provider: str
    model: str
    response_id: str | None
    request_metadata: dict


class LLMProvider(Protocol):
    async def generate_structured(
        self,
        *,
        prompt_name: str,
        prompt_version: str,
        system_instructions: str,
        user_content: str,
        response_model: type[T],
        request_metadata: dict | None = None,
        max_output_tokens: int | None = None,
    ) -> LLMResult[T]: ...
