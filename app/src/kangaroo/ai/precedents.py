"""Precedent retrieval: embed a short case description and find similar past decisions.

Each user's runs build their own memory. A search sees only that user's precedents
and the shared seed ones, and never a precedent for the case being decided (or for the
stored case a meeting cut it from).

Architecture
------------
    [app.py, evaluation/run.py, evaluation/learning.py]
        --> PrecedentIndex(embedder, store, limit) --> handed to build_graph()

    [ai/agents/precedent_search.py node]
        +--> describe_case(case, intake) --> description
        +--> PrecedentIndex.embed(description) --> Embedder.embed() --> [Workers AI]
        |        (PrecedentsUnavailableError if no embedder is configured)
        +--> PrecedentIndex.search(embedding, user_id, exclude_case_ids)
                 --> PrecedentStore.search_precedents() --> [Postgres / in-memory repo]

    [ai/agents/runner.py] --> PrecedentIndex.embed()   (when saving a finished decision)
"""

import logging
from collections.abc import Sequence
from typing import Protocol

from kangaroo.ai.embeddings import Embedder
from kangaroo.models.agent_io import IntakeResult
from kangaroo.models.case import Case
from kangaroo.models.precedent import DEFAULT_USER, Precedent

logger = logging.getLogger(__name__)

__all__ = ["DEFAULT_USER", "PrecedentIndex", "PrecedentStore", "describe_case"]


class PrecedentStore(Protocol):
    async def search_precedents(
        self,
        embedding: list[float],
        limit: int,
        *,
        user_id: str,
        exclude_case_ids: Sequence[str] = (),
    ) -> list[Precedent]: ...


class PrecedentsUnavailableError(RuntimeError):
    pass


def describe_case(case: Case, intake: IntakeResult) -> str:
    """A short description of the case, stored with its decision and used as the search query.

    The decisive facts carry what the policy turns on, so two cases with the same action
    but different meetings (an objection answered or not) don't look the same.
    """
    content = case.content
    description = (
        f"{content.meeting_type} meeting. {intake.action_class} action: {intake.action_summary} "
        f"Candidate action: {content.candidate_action}"
    )
    facts = intake.decisive_facts.strip()

    return f"{description} Facts: {facts}" if facts else description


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

    async def search(
        self, embedding: list[float], user_id: str, exclude_case_ids: Sequence[str]
    ) -> list[Precedent]:
        """The user's nearest past decisions, leaving out any for the excluded cases."""
        return await self.store.search_precedents(
            embedding, self.limit, user_id=user_id, exclude_case_ids=exclude_case_ids
        )
