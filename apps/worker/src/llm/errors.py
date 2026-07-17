"""LLM-layer error types."""

from __future__ import annotations

from pydantic import ValidationError

from .base import LLMUsage


class BillableValidationError(Exception):
    """Provider returned a billable response that failed schema validation."""

    def __init__(
        self,
        message: str,
        *,
        cause: ValidationError | None = None,
        usage: LLMUsage | None = None,
        response_id: str | None = None,
        actual_cost_usd: float | None = None,
    ) -> None:
        self.cause = cause
        self.usage = usage
        self.response_id = response_id
        self.actual_cost_usd = actual_cost_usd
        super().__init__(message)
