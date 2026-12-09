"""Precedent retrieval: embed a short case description and find similar past decisions."""

import logging
from typing import Protocol

from kangaroo.ai.embeddings import Embedder
from kangaroo.models.agent_io import IntakeResult
from kangaroo.models.case import Case
from kangaroo.models.precedent import Precedent

logger = logging.getLogger(__name__)


class PrecedentStore(Protocol):
    async def search_precedents(self, embedding: list[float], limit: int) -> list[Precedent]: ...


class PrecedentsUnavailableError(RuntimeError):
    pass


def describe_case(case: Case, intake: IntakeResult) -> str:
    """A short description of the case, stored with its decision and used as the search query."""
    content = case.content

    return (
        f"{content.meeting_type} meeting. {intake.action_class} action: {intake.action_summary} "
        f"Candidate action: {content.candidate_action}"
    )


class PrecedentIndex:
    def __init__(self, embedder: Embedder | None, store: PrecedentStore, limit: int = 3) -> None:
        self.embedder = embedder
        self.store = store
        self.limit = limit

    async def embed(self, description: str) -> list[float]:
        if self.embedder is None:
            raise PrecedentsUnavailableError("No embedding model is configured.")

        [vector] = await self.embedder.embed([description])

        return vector

    async def search(self, embedding: list[float]) -> list[Precedent]:
        return await self.store.search_precedents(embedding, self.limit)
