"""Text embeddings for precedent search (Cloudflare Workers AI).

Architecture
------------
    [app.py, seed.py, evaluation/run.py, evaluation/learning.py]
            |
            v
    CloudflareEmbedder.from_settings(settings) --> None if no account ID / API token
            |
            v
    CloudflareEmbedder.embed(texts)
            |  POST /accounts/{account_id}/ai/run/{model}
            v
    [Cloudflare Workers AI] --> one 768-dim vector per text  (else EmbeddingError)

    embed() is called by: PrecedentIndex.embed() [ai/precedents.py],
                          seed.add_seed_precedents(), learning.embed_seeds()
    EMBEDDING_DIM --> [db/tables.py] pgvector column size
"""

from typing import Protocol

import httpx

from kangaroo.config import Settings

# @cf/baai/bge-base-en-v1.5 returns 768-dimension vectors.
EMBEDDING_DIM = 768


class Embedder(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class EmbeddingError(RuntimeError):
    pass


class CloudflareEmbedder:
    """Calls the Workers AI REST endpoint directly: the cloudflare SDK (5.10) encodes the
    slashes in `@cf/baai/...` as %2F, and the API then answers "No route for that URI"."""

    def __init__(self, account_id: str, api_token: str, model: str) -> None:
        self.account_id = account_id
        self.model = model
        self._client = httpx.AsyncClient(
            base_url="https://api.cloudflare.com/client/v4",
            headers={"Authorization": f"Bearer {api_token}"},
            timeout=60,
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> "CloudflareEmbedder | None":
        """None when Workers AI isn't configured; precedent search is then skipped."""
        token = settings.cloudflare_api_token.get_secret_value()

        if not settings.cloudflare_account_id or not token:
            return None

        return cls(settings.cloudflare_account_id, token, settings.kangaroo_embedding_model)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        response = await self._client.post(
            f"/accounts/{self.account_id}/ai/run/{self.model}", json={"text": texts}
        )
        response.raise_for_status()
        result = response.json().get("result")
        data = result.get("data") if isinstance(result, dict) else None

        if not isinstance(data, list) or len(data) != len(texts):
            raise EmbeddingError(f"{self.model} returned no embeddings for {len(texts)} text(s).")

        return [[float(x) for x in vector] for vector in data]
