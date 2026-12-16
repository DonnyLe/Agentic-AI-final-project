"""Seed the app database (KANGAROO_ENV picks it): corpus, demo meetings, labels, precedents.

Cases and labels are upserted. Seed precedents are replaced, so re-running is safe;
precedents saved by runs and reviewers are kept.

Architecture
------------
    __main__ --> setup_logging(), then asyncio.run(seed())

    seed()
      +--> get_settings() --> PostgresRepository(make_engine()) [db/postgres.py] --> [Postgres]
      +--> load_cases() [data.py] --> repo.upsert_cases(source="corpus")
      +--> load_golden_labels() [data.py] --> repo.upsert_golden_labels()
      +--> CloudflareEmbedder.from_settings() [ai/embeddings.py]  (None: skip, return)
      +--> add_seed_precedents(repo, embedder)
      |      load_seed_precedents() [data.py]
      |      --> embedder.embed(descriptions) --> [Workers AI]
      |      --> repo.delete_seed_precedents() --> repo.add_precedent() per precedent
      +--> repo.close()  (always, in finally)

    [evaluation/run.py] seeded_store() --> add_seed_precedents()  (into an InMemoryRepository)
"""

import asyncio
import logging

from kangaroo.ai.embeddings import CloudflareEmbedder, Embedder
from kangaroo.config import get_settings, setup_logging
from kangaroo.data import (
    load_cases,
    load_demo_meetings,
    load_golden_labels,
    load_seed_precedents,
)
from kangaroo.db.postgres import PostgresRepository, make_engine
from kangaroo.db.repository import Repository

logger = logging.getLogger(__name__)


async def add_seed_precedents(repo: Repository, embedder: Embedder) -> int:
    """Replace the seed precedents with freshly embedded ones and return how many there are."""
    precedents = load_seed_precedents()
    vectors = await embedder.embed([p.description for p in precedents])
    await repo.delete_seed_precedents()

    for precedent, vector in zip(precedents, vectors, strict=True):
        await repo.add_precedent(precedent, vector)

    return len(precedents)


async def seed() -> None:
    settings = get_settings()
    repo = PostgresRepository(make_engine(settings.async_database_url))

    try:
        cases = load_cases()
        await repo.upsert_cases(cases, source="corpus")
        await repo.upsert_golden_labels(load_golden_labels())
        logger.info("upserted %d cases and their golden labels", len(cases))

        # Seeded data like the corpus, so it doesn't shift the C-### numbering of meeting cases.
        demos = load_demo_meetings()
        await repo.upsert_cases(demos, source="corpus")
        logger.info("upserted %d demo meetings", len(demos))

        embedder = CloudflareEmbedder.from_settings(settings)

        if embedder is None:
            logger.warning("CLOUDFLARE_* not set: skipped seed precedents")
            return

        logger.info("loaded %d seed precedents", await add_seed_precedents(repo, embedder))
    finally:
        await repo.close()


if __name__ == "__main__":
    setup_logging()
    asyncio.run(seed())
