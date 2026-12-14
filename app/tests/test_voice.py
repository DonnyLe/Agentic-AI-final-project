"""Voice approvals: signed session tokens, the session endpoint and the webhook tool."""

import asyncio
import base64
import hashlib
import hmac
import json
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import respx
from pydantic import SecretStr
from test_api import make_services, open_client, script, start_and_wait

from kangaroo.app import create_app
from kangaroo.config import Settings
from kangaroo.voice import VoiceTokenError, VoiceTokens

SECRET = "hook-secret"
AGENT_ID = "agent_test"
SIGNED_URL = "wss://api.elevenlabs.io/v1/convai/conversation?agent_id=agent_test&token=abc"


def voice_settings(access_token: str = "") -> Settings:
    return Settings(
        _env_file=None,
        elevenlabs_api_key=SecretStr("xi-key"),
        elevenlabs_agent_id=AGENT_ID,
        elevenlabs_webhook_secret=SecretStr(SECRET),
        kangaroo_access_token=SecretStr(access_token),
    )


def test_token_round_trip_and_tamper() -> None:
    tokens = VoiceTokens(SECRET)
    evaluation_id = uuid.uuid4()
    token = tokens.mint(evaluation_id, ["Dev Patel"], ttl_seconds=60)

    assert tokens.verify(token) == (evaluation_id, ["Dev Patel"])

    payload, signature = token.rsplit(".", 1)

    with pytest.raises(VoiceTokenError):
        tokens.verify(f"{payload}x.{signature}")

    with pytest.raises(VoiceTokenError):
        VoiceTokens("another-secret").verify(token)

    with pytest.raises(VoiceTokenError):
        tokens.verify("garbage")


def test_token_expires() -> None:
    tokens = VoiceTokens(SECRET)
    token = tokens.mint(uuid.uuid4(), ["Dev Patel"], ttl_seconds=-1)

    with pytest.raises(VoiceTokenError, match="expired"):
        tokens.verify(token)


def test_non_ascii_signature_is_just_invalid() -> None:
    with pytest.raises(VoiceTokenError):
        VoiceTokens(SECRET).verify("abc.é")


def test_tokens_are_not_signed_with_the_raw_webhook_secret() -> None:
    """The browser holds a token, so the header secret must not be the signing key."""
    evaluation_id = uuid.uuid4()
    claims = json.dumps({"e": str(evaluation_id), "a": ["Dev Patel"], "x": int(time.time()) + 60})
    payload = base64.urlsafe_b64encode(claims.encode()).decode()
    forged = f"{payload}.{hmac.new(SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()}"

    with pytest.raises(VoiceTokenError):
        VoiceTokens(SECRET).verify(forged)


def test_token_needs_a_secret() -> None:
    with pytest.raises(ValueError, match="secret"):
        VoiceTokens("")


@pytest.fixture
async def voice_client(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    models = script("T2", ["R2.3"], proposer="Maya Chen", runs=2)
    app = create_app(await make_services(models), voice_settings(), frontend_dist=tmp_path)

    async for test_client in open_client(app):
        yield test_client


def session_body(detail: dict, approver: str = "Dev Patel") -> dict:
    return {"evaluation_id": detail["evaluation"]["id"], "approver": approver}


@respx.mock
async def test_session_returns_signed_url_and_variables(voice_client: httpx.AsyncClient) -> None:
    route = respx.get("https://api.elevenlabs.io/v1/convai/conversation/get-signed-url").respond(
        json={"signed_url": SIGNED_URL}
    )
    detail = await start_and_wait(voice_client, "K-109")

    response = await voice_client.post("/api/voice/session", json=session_body(detail))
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

    # The token in the variables is bound to this run and this approver.
    evaluation_id, approvers = VoiceTokens(SECRET).verify(variables["session_token"])

    assert str(evaluation_id) == detail["evaluation"]["id"]
    assert approvers == ["Dev Patel"]


@respx.mock
async def test_session_refuses_the_proposer(voice_client: httpx.AsyncClient) -> None:
    respx.get("https://api.elevenlabs.io/v1/convai/conversation/get-signed-url").respond(
        json={"signed_url": SIGNED_URL}
    )
    detail = await start_and_wait(voice_client, "K-109")

    response = await voice_client.post(
        "/api/voice/session", json=session_body(detail, "maya  chen")
    )

    assert response.status_code == 409
    assert "proposed" in response.json()["detail"]


@respx.mock
async def test_session_needs_a_run_waiting_for_review(voice_client: httpx.AsyncClient) -> None:
    respx.get("https://api.elevenlabs.io/v1/convai/conversation/get-signed-url").respond(
        json={"signed_url": SIGNED_URL}
    )
    missing = {"evaluation_id": str(uuid.uuid4()), "approver": "Dev Patel"}
    detail = await start_and_wait(voice_client, "K-109")
    review_url = f"/api/evaluations/{detail['evaluation']['id']}/reviewer-decision"
    await voice_client.post(review_url, json={"decision": "approve", "reviewer": "Dev Patel"})

    unknown = await voice_client.post("/api/voice/session", json=missing)
    decided = await voice_client.post("/api/voice/session", json=session_body(detail))

    assert unknown.status_code == 404
    assert decided.status_code == 409


@respx.mock
async def test_session_reports_elevenlabs_failure(voice_client: httpx.AsyncClient) -> None:
    respx.get("https://api.elevenlabs.io/v1/convai/conversation/get-signed-url").respond(401)
    detail = await start_and_wait(voice_client, "K-109")

    response = await voice_client.post("/api/voice/session", json=session_body(detail))

    assert response.status_code == 502


async def test_session_is_off_without_elevenlabs_settings(tmp_path: Path) -> None:
    app = create_app(
        await make_services(script("T2", ["R2.3"], proposer="Maya Chen")),
        Settings(_env_file=None),
        frontend_dist=tmp_path,
    )

    async for client in open_client(app):
        detail = await start_and_wait(client, "K-109")
        response = await client.post("/api/voice/session", json=session_body(detail))

        assert response.status_code == 503


def decision_body(token: str, decision: str = "approve", reason: str = "") -> dict:
    return {"session_token": token, "decision": decision, "reason": reason}


def token_for(detail: dict, approver: str = "Dev Patel", ttl: int = 60) -> str:
    evaluation_id = uuid.UUID(detail["evaluation"]["id"])

    return VoiceTokens(SECRET).mint(evaluation_id, [approver], ttl_seconds=ttl)


async def test_spoken_approval_runs_the_action(voice_client: httpx.AsyncClient) -> None:
    detail = await start_and_wait(voice_client, "K-109")

    response = await voice_client.post(
        "/api/voice/decision",
        json=decision_body(token_for(detail)),
        headers={"X-Voice-Secret": SECRET},
    )
    after = (await voice_client.get(f"/api/runs/{detail['evaluation']['id']}")).json()

    assert response.status_code == 200
    assert response.json() == {"recorded": True, "decision": "approve", "message": "Approved."}
    assert after["evaluation"]["review_status"] == "approved"
    assert [(a["operation"], a["authorized_by"]) for a in after["actions"]] == [
        ("file_ticket", "Dev Patel")
    ]
    assert after["reviews"][0]["reviewer"] == "Dev Patel"


async def test_spoken_rejection_keeps_the_reason_and_runs_nothing(
    voice_client: httpx.AsyncClient,
) -> None:
    detail = await start_and_wait(voice_client, "K-109")

    response = await voice_client.post(
        "/api/voice/decision",
        json=decision_body(token_for(detail), "reject", "the owner is unclear"),
        headers={"X-Voice-Secret": SECRET},
    )
    after = (await voice_client.get(f"/api/runs/{detail['evaluation']['id']}")).json()
    precedents = (await voice_client.get("/api/precedents")).json()

    assert response.status_code == 200
    assert response.json()["message"] == "Rejected."
    assert after["evaluation"]["review_status"] == "rejected"
    assert after["actions"] == []
    assert after["reviews"][0]["note"] == "the owner is unclear"
    # Declining by voice records no outcome, so it can't pass for a human correction.
    assert after["reviews"][0]["outcome"] is None
    assert [p["source"] for p in precedents] == ["agent"]


async def test_spoken_rejection_needs_a_reason(voice_client: httpx.AsyncClient) -> None:
    detail = await start_and_wait(voice_client, "K-109")

    response = await voice_client.post(
        "/api/voice/decision",
        json=decision_body(token_for(detail), "reject", "  "),
        headers={"X-Voice-Secret": SECRET},
    )

    assert response.status_code == 409


@pytest.mark.parametrize("secret", [None, "wrong"])
async def test_decision_needs_the_webhook_secret(
    voice_client: httpx.AsyncClient, secret: str | None
) -> None:
    detail = await start_and_wait(voice_client, "K-109")
    headers = {} if secret is None else {"X-Voice-Secret": secret}

    response = await voice_client.post(
        "/api/voice/decision", json=decision_body(token_for(detail)), headers=headers
    )
    after = (await voice_client.get(f"/api/runs/{detail['evaluation']['id']}")).json()

    assert response.status_code == 401
    assert after["evaluation"]["review_status"] == "pending"


async def test_a_non_ascii_secret_is_refused_not_a_500(voice_client: httpx.AsyncClient) -> None:
    detail = await start_and_wait(voice_client, "K-109")

    response = await voice_client.post(
        "/api/voice/decision",
        json=decision_body(token_for(detail)),
        headers=[(b"x-voice-secret", "é".encode("latin-1"))],
    )

    assert response.status_code == 401


async def test_decision_refuses_bad_and_expired_tokens(voice_client: httpx.AsyncClient) -> None:
    detail = await start_and_wait(voice_client, "K-109")
    headers = {"X-Voice-Secret": SECRET}

    forged = await voice_client.post(
        "/api/voice/decision", json=decision_body("not.a-token"), headers=headers
    )
    expired = await voice_client.post(
        "/api/voice/decision",
        json=decision_body(token_for(detail, ttl=-1)),
        headers=headers,
    )

    assert forged.status_code == 401
    assert expired.status_code == 401


async def test_a_token_cannot_decide_a_different_run(voice_client: httpx.AsyncClient) -> None:
    first = await start_and_wait(voice_client, "K-109")
    second = await start_and_wait(voice_client, "K-045")
    # The caller only supplies the token: it names the run, so it can only decide the first.
    response = await voice_client.post(
        "/api/voice/decision",
        json=decision_body(token_for(first)),
        headers={"X-Voice-Secret": SECRET},
    )
    other = (await voice_client.get(f"/api/runs/{second['evaluation']['id']}")).json()

    assert response.status_code == 200
    assert other["evaluation"]["review_status"] == "pending"


async def test_the_proposer_cannot_approve_by_voice(voice_client: httpx.AsyncClient) -> None:
    detail = await start_and_wait(voice_client, "K-109")

    response = await voice_client.post(
        "/api/voice/decision",
        json=decision_body(token_for(detail, "Maya Chen")),
        headers={"X-Voice-Secret": SECRET},
    )

    assert response.status_code == 409
    assert "can't approve" in response.json()["detail"]


async def test_a_second_decision_is_refused(voice_client: httpx.AsyncClient) -> None:
    detail = await start_and_wait(voice_client, "K-109")
    headers = {"X-Voice-Secret": SECRET}
    body = decision_body(token_for(detail))

    first = await voice_client.post("/api/voice/decision", json=body, headers=headers)
    second = await voice_client.post("/api/voice/decision", json=body, headers=headers)
    after = (await voice_client.get(f"/api/runs/{detail['evaluation']['id']}")).json()

    assert first.status_code == 200
    assert second.status_code == 409
    assert len(after["actions"]) == 1


async def test_the_decision_webhook_works_with_an_access_token(tmp_path: Path) -> None:
    """ElevenLabs can't send X-Access-Token; the webhook has its own secret instead."""
    app = create_app(
        await make_services(script("T2", ["R2.3"], proposer="Maya Chen")),
        voice_settings("s3cret"),
        frontend_dist=tmp_path,
    )

    async for client in open_client(app):
        protected = {"X-Access-Token": "s3cret"}
        started = await client.post("/api/runs", json={"case_id": "K-109"}, headers=protected)
        evaluation_id = started.json()["evaluation_id"]

        for _ in range(200):
            run = (await client.get(f"/api/runs/{evaluation_id}", headers=protected)).json()

            if run["evaluation"]["status"] != "running":
                break

            await asyncio.sleep(0.01)

        token = VoiceTokens(SECRET).mint(uuid.UUID(evaluation_id), ["Dev Patel"], 60)
        response = await client.post(
            "/api/voice/decision",
            json=decision_body(token),
            headers={"X-Voice-Secret": SECRET},
        )

        assert response.status_code == 200


@respx.mock
async def test_session_keeps_only_people_the_tier_allows(voice_client: httpx.AsyncClient) -> None:
    respx.get("https://api.elevenlabs.io/v1/convai/conversation/get-signed-url").respond(
        json={"signed_url": SIGNED_URL}
    )
    detail = await start_and_wait(voice_client, "K-109")
    # A T2 ticket: engineers on the roster who didn't propose it. Priya isn't on the roster.
    everyone = ["Maya Chen", "Priya Nair", "Dev Patel", "Sam Whitfield"]

    outsider = await voice_client.post(
        "/api/voice/session", json=session_body(detail, "Priya Nair")
    )
    room = await voice_client.post(
        "/api/voice/session",
        json={"evaluation_id": detail["evaluation"]["id"], "approvers": everyone},
    )
    variables = room.json()["dynamic_variables"]

    assert outsider.status_code == 409
    assert "an engineer who is not a proposer" in outsider.json()["detail"]
    assert room.status_code == 200
    assert variables["approver_name"] == "Dev Patel or Sam Whitfield"
    assert VoiceTokens(SECRET).verify(variables["session_token"])[1] == [
        "Dev Patel",
        "Sam Whitfield",
    ]


async def test_with_several_approvers_the_agent_must_say_who_decided(
    voice_client: httpx.AsyncClient,
) -> None:
    detail = await start_and_wait(voice_client, "K-109")
    evaluation_id = uuid.UUID(detail["evaluation"]["id"])
    token = VoiceTokens(SECRET).mint(evaluation_id, ["Dev Patel", "Sam Whitfield"], 60)
    headers = {"X-Voice-Secret": SECRET}

    nobody = await voice_client.post(
        "/api/voice/decision", json=decision_body(token), headers=headers
    )
    stranger = await voice_client.post(
        "/api/voice/decision",
        json={**decision_body(token), "approver": "Maya Chen"},
        headers=headers,
    )
    sam = await voice_client.post(
        "/api/voice/decision",
        json={**decision_body(token), "approver": "sam whitfield"},
        headers=headers,
    )
    after = (await voice_client.get(f"/api/runs/{evaluation_id}")).json()

    assert nobody.status_code == 409
    assert stranger.status_code == 409
    assert sam.status_code == 200
    assert after["reviews"][0]["reviewer"] == "Sam Whitfield"
