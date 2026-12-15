"""Voice approvals: the session endpoint."""

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import respx
from fakes import make_services, open_client, script, start_and_wait
from pydantic import SecretStr

from kangaroo.app import create_app
from kangaroo.config import Settings

AGENT_ID = "agent_test"
SIGNED_URL = "wss://api.elevenlabs.io/v1/convai/conversation?agent_id=agent_test&token=abc"
SIGNED_URL_ENDPOINT = "https://api.elevenlabs.io/v1/convai/conversation/get-signed-url"


def voice_settings() -> Settings:
    return Settings(
        _env_file=None, elevenlabs_api_key=SecretStr("xi-key"), elevenlabs_agent_id=AGENT_ID
    )


@pytest.fixture
async def voice_client(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    models = script("T2", ["R2.3"], proposer="Maya Chen", runs=2)
    app = create_app(await make_services(models), voice_settings(), frontend_dist=tmp_path)

    async for test_client in open_client(app):
        yield test_client


def session_body(detail: dict, *approvers: str) -> dict:
    return {"evaluation_id": detail["evaluation"]["id"], "approvers": list(approvers)}


@respx.mock
async def test_session_returns_signed_url_and_variables(voice_client: httpx.AsyncClient) -> None:
    route = respx.get(SIGNED_URL_ENDPOINT).respond(json={"signed_url": SIGNED_URL})
    detail = await start_and_wait(voice_client, "K-109")

    response = await voice_client.post("/api/voice/session", json=session_body(detail, "Dev Patel"))
    body = response.json()
    variables = body["dynamic_variables"]

    assert response.status_code == 200
    assert body["signed_url"] == SIGNED_URL
    assert route.calls.last.request.url.params["agent_id"] == AGENT_ID
    assert route.calls.last.request.headers["xi-api-key"] == "xi-key"
    assert variables["approver_name"] == "Dev Patel"
    assert variables["proposer"] == "Maya Chen"
    assert variables["action"]
    assert variables["summary"]


@respx.mock
async def test_session_refuses_the_proposer(voice_client: httpx.AsyncClient) -> None:
    respx.get(SIGNED_URL_ENDPOINT).respond(json={"signed_url": SIGNED_URL})
    detail = await start_and_wait(voice_client, "K-109")

    response = await voice_client.post(
        "/api/voice/session", json=session_body(detail, "maya  chen")
    )

    assert response.status_code == 409
    assert "proposed" in response.json()["detail"]


@respx.mock
async def test_session_needs_a_run_waiting_for_review(voice_client: httpx.AsyncClient) -> None:
    respx.get(SIGNED_URL_ENDPOINT).respond(json={"signed_url": SIGNED_URL})
    missing = {"evaluation_id": str(uuid.uuid4()), "approvers": ["Dev Patel"]}
    detail = await start_and_wait(voice_client, "K-109")
    review_url = f"/api/evaluations/{detail['evaluation']['id']}/reviewer-decision"
    await voice_client.post(review_url, json={"decision": "approve", "reviewer": "Dev Patel"})

    unknown = await voice_client.post("/api/voice/session", json=missing)
    decided = await voice_client.post("/api/voice/session", json=session_body(detail, "Dev Patel"))

    assert unknown.status_code == 404
    assert decided.status_code == 409


@respx.mock
async def test_session_reports_elevenlabs_failure(voice_client: httpx.AsyncClient) -> None:
    respx.get(SIGNED_URL_ENDPOINT).respond(401)
    detail = await start_and_wait(voice_client, "K-109")

    response = await voice_client.post("/api/voice/session", json=session_body(detail, "Dev Patel"))

    assert response.status_code == 502


async def test_session_is_off_without_elevenlabs_settings(tmp_path: Path) -> None:
    app = create_app(
        await make_services(script("T2", ["R2.3"], proposer="Maya Chen")),
        Settings(_env_file=None),
        frontend_dist=tmp_path,
    )

    async for client in open_client(app):
        detail = await start_and_wait(client, "K-109")
        response = await client.post("/api/voice/session", json=session_body(detail, "Dev Patel"))

        assert response.status_code == 503


@respx.mock
async def test_session_keeps_only_people_the_tier_allows(voice_client: httpx.AsyncClient) -> None:
    respx.get(SIGNED_URL_ENDPOINT).respond(json={"signed_url": SIGNED_URL})
    detail = await start_and_wait(voice_client, "K-109")
    # A T2 ticket: engineers on the roster who didn't propose it. Priya isn't on the roster.
    everyone = ["Maya Chen", "Priya Nair", "Dev Patel", "Sam Whitfield"]

    outsider = await voice_client.post(
        "/api/voice/session", json=session_body(detail, "Priya Nair")
    )
    room = await voice_client.post("/api/voice/session", json=session_body(detail, *everyone))

    assert outsider.status_code == 409
    assert "an engineer who is not a proposer" in outsider.json()["detail"]
    assert room.status_code == 200
    assert room.json()["dynamic_variables"]["approver_name"] == "Dev Patel or Sam Whitfield"
