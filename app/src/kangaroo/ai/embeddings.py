"""Text embeddings for precedent search: Cloudflare Workers AI, or a local Ollama model."""

from typing import Any, Protocol

import httpx
from cloudflare import AsyncCloudflare

from kangaroo.config import Settings

# @cf/baai/bge-base-en-v1.5 and nomic-embed-text both return 768-dimension vectors.
EMBEDDING_DIM = 768


class Embedder(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class EmbeddingError(RuntimeError):
    pass


class CloudflareEmbedder:
    def __init__(self, account_id: str, api_token: str, model: str) -> None:
        self.account_id = account_id
        self.model = model
        self._client = AsyncCloudflare(api_token=api_token)

    @classmethod
    def from_settings(cls, settings: Settings) -> "CloudflareEmbedder | None":
        """None when Workers AI isn't configured; precedent search is then skipped."""
        token = settings.cloudflare_api_token.get_secret_value()

        if not settings.cloudflare_account_id or not token:
            return None

        return cls(settings.cloudflare_account_id, token, settings.kangaroo_embedding_model)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        result: Any = await self._client.ai.run(self.model, account_id=self.account_id, text=texts)
        data = result.get("data") if isinstance(result, dict) else getattr(result, "data", None)

        if not isinstance(data, list) or len(data) != len(texts):
            raise EmbeddingError(f"{self.model} returned no embeddings for {len(texts)} text(s).")

        return [[float(x) for x in vector] for vector in data]


class OllamaEmbedder:
    """Embeds through an OpenAI-compatible /embeddings endpoint, such as Ollama's."""

    def __init__(self, base_url: str, model: str) -> None:
        self.model = model
        self._client = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=60)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        response = await self._client.post(
            "/embeddings", json={"model": self.model, "input": texts}
        )
        response.raise_for_status()
        data = response.json().get("data")

        if not isinstance(data, list) or len(data) != len(texts):
            raise EmbeddingError(f"{self.model} returned no embeddings for {len(texts)} text(s).")

        vectors = [[float(x) for x in item["embedding"]] for item in data]

        if any(len(vector) != EMBEDDING_DIM for vector in vectors):
            raise EmbeddingError(
                f"{self.model} returns {len(vectors[0])}-dimension vectors; "
                f"precedents are stored as {EMBEDDING_DIM}."
            )

        return vectors


def build_embedder(settings: Settings) -> Embedder | None:
    """The embedder named by KANGAROO_EMBEDDER, or None when it isn't configured."""
    if settings.kangaroo_embedder == "ollama":
        return OllamaEmbedder(settings.llm_base_url, settings.kangaroo_ollama_embedding_model)

    return CloudflareEmbedder.from_settings(settings)
