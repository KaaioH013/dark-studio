"""Research search provider abstraction (no paid search in Marco 2)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class SearchResultItem:
    url: str
    title: str | None = None
    snippet: str | None = None


class ResearchSearchProvider(ABC):
    """Abstract provider for external research search."""

    @abstractmethod
    async def search(self, query: str, *, max_results: int = 10) -> list[SearchResultItem]:
        """Return ranked search results for *query*."""
