"""Embedder tests against a mocked Workers AI endpoint."""

import httpx
import respx

from kangaroo.ai.embeddings import EMBEDDING_DIM, CloudflareEmbedder


@respx.mock
async def test_cloudflare_keeps_the_model_slashes_in_the_url() -> None:
    url = "https://api.cloudflare.com/client/v4/accounts/acct/ai/run/@cf/baai/bge-base-en-v1.5"
    route = respx.post(url).mock(
        return_value=httpx.Response(200, json={"result": {"data": [[0.1] * EMBEDDING_DIM]}})
    )

    embedder = CloudflareEmbedder("acct", "token", "@cf/baai/bge-base-en-v1.5")
    vectors = await embedder.embed(["a"])

    assert len(vectors) == 1
    assert route.calls.last.request.headers["authorization"] == "Bearer token"
