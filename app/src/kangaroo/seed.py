"""Load the corpus, golden labels and seed precedents into the app database.

Usage (from app/):
  uv run python -m kangaroo.seed                 # local database (app/.env)
  KANGAROO_ENV=prod uv run python -m kangaroo.seed

Cases and labels are upserted. Seed precedents are replaced, so re-running is safe;
precedents saved by runs and reviewers are kept.
"""

import asyncio
import logging

from kangaroo.ai.embeddings import CloudflareEmbedder
from kangaroo.config import get_settings, setup_logging
from kangaroo.data import load_cases, load_golden_labels, load_seed_precedents
from kangaroo.db.postgres import PostgresRepository, make_engine

logger = logging.getLogger(__name__)


async def seed() -> None:
    settings = get_settings()
    repo = PostgresRepository(make_engine(settings.async_database_url))

    try:
        cases = load_cases()
        await repo.upsert_cases(cases, source="corpus")
        await repo.upsert_golden_labels(load_golden_labels())
        logger.info("upserted %d cases and their golden labels", len(cases))

        embedder = CloudflareEmbedder.from_settings(settings)

        if embedder is None:
            logger.warning("CLOUDFLARE_* not set: skipped seed precedents")
            return

        precedents = load_seed_precedents()
        vectors = await embedder.embed([p.description for p in precedents])
        await repo.delete_seed_precedents()

        for precedent, vector in zip(precedents, vectors, strict=True):
            await repo.add_precedent(precedent, vector)

        logger.info("loaded %d seed precedents", len(precedents))
    finally:
        await repo.close()


if __name__ == "__main__":
    setup_logging()
    asyncio.run(seed())
