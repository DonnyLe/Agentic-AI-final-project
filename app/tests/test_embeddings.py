"""Embedder tests against a mocked OpenAI-compatible /embeddings endpoint."""

import httpx
import pytest
import respx

from kangaroo.ai.embeddings import (
    EMBEDDING_DIM,
    CloudflareEmbedder,
    EmbeddingError,
    OllamaEmbedder,
    build_embedder,
)
from kangaroo.config import Settings

BASE = "http://ollama.test/v1"


def _reply(*vectors: list[float]) -> httpx.Response:
    return httpx.Response(200, json={"data": [{"embedding": v} for v in vectors]})


@respx.mock
async def test_ollama_embeds_in_order() -> None:
    route = respx.post(f"{BASE}/embeddings").mock(
        return_value=_reply([0.5] * EMBEDDING_DIM, [1.0] * EMBEDDING_DIM)
    )

    vectors = await OllamaEmbedder(BASE, "nomic-embed-text").embed(["a", "b"])

    assert [v[0] for v in vectors] == [0.5, 1.0]
    assert b'"input":["a","b"]' in route.calls.last.request.content.replace(b" ", b"")


@respx.mock
async def test_ollama_rejects_wrong_dimension() -> None:
    respx.post(f"{BASE}/embeddings").mock(return_value=_reply([0.1] * 1024))

    with pytest.raises(EmbeddingError, match="1024-dimension"):
        await OllamaEmbedder(BASE, "mxbai-embed-large").embed(["a"])


@respx.mock
async def test_ollama_rejects_missing_vectors() -> None:
    respx.post(f"{BASE}/embeddings").mock(return_value=_reply())

    with pytest.raises(EmbeddingError):
        await OllamaEmbedder(BASE, "nomic-embed-text").embed(["a"])


def test_build_embedder_picks_by_setting() -> None:
    ollama = Settings(_env_file=None, kangaroo_embedder="ollama", llm_base_url=BASE)
    cloudflare = Settings(
        _env_file=None, cloudflare_account_id="acct", cloudflare_api_token="token"
    )

    assert isinstance(build_embedder(ollama), OllamaEmbedder)
    assert isinstance(build_embedder(cloudflare), CloudflareEmbedder)
    assert build_embedder(Settings(_env_file=None)) is None
