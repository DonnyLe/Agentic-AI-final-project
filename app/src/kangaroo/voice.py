"""Voice approvals: an ElevenLabs agent in the approver's browser asks for a decision.

The page asks `/api/voice/session` for a signed ElevenLabs URL plus a session token. The
token names ONE run and the people who may decide it (by the policy's tier table, never a
proposer), and is signed and short-lived. With several, the agent asks who is deciding. The
agent hands it back to `/api/voice/decision` (a webhook tool), so the model never chooses
which run to decide.
"""

import base64
import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass

import httpx

from kangaroo.config import Settings
from kangaroo.db.records import EvaluationRecord
from kangaroo.models.decision import Verdict

ELEVENLABS_SIGNED_URL = "https://api.elevenlabs.io/v1/convai/conversation/get-signed-url"
SPOKEN_LIMIT = 220


class VoiceTokenError(ValueError):
    """The session token is malformed, forged or expired."""


class VoiceUnavailableError(RuntimeError):
    """ElevenLabs couldn't be reached or refused the request."""


class VoiceTokens:
    def __init__(self, secret: str) -> None:
        if not secret:
            raise ValueError("A voice token secret is required.")

        # The browser holds tokens, and the webhook secret also goes in a header, so tokens are
        # signed with a key derived from it, not with the secret itself.
        self._key = hmac.new(secret.encode(), b"kangaroo-voice-token", hashlib.sha256).digest()

    def _sign(self, payload: str) -> str:
        return hmac.new(self._key, payload.encode(), hashlib.sha256).hexdigest()

    def mint(self, evaluation_id: uuid.UUID, approvers: list[str], ttl_seconds: int) -> str:
        claims = {"e": str(evaluation_id), "a": approvers, "x": int(time.time()) + ttl_seconds}
        payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()

        return f"{payload}.{self._sign(payload)}"

    def verify(self, token: str) -> tuple[uuid.UUID, list[str]]:
        payload, _, signature = token.partition(".")

        expected = self._sign(payload).encode()

        if not payload or not hmac.compare_digest(signature.encode(), expected):
            raise VoiceTokenError("Invalid session token.")

        try:
            claims = json.loads(base64.urlsafe_b64decode(payload))
            evaluation_id = uuid.UUID(claims["e"])
            approvers = [str(name) for name in claims["a"]]
            expires = int(claims["x"])
        except (ValueError, KeyError, TypeError) as error:
            raise VoiceTokenError("Invalid session token.") from error

        if not approvers:
            raise VoiceTokenError("Invalid session token.")

        if expires < time.time():
            raise VoiceTokenError("The session token expired.")

        return evaluation_id, approvers


@dataclass(frozen=True)
class VoiceConfig:
    api_key: str
    agent_id: str
    webhook_secret: str
    token_seconds: int

    @classmethod
    def from_settings(cls, settings: Settings) -> "VoiceConfig | None":
        """None unless ElevenLabs is fully configured; voice stays off, cards still work."""
        config = cls(
            settings.elevenlabs_api_key.get_secret_value(),
            settings.elevenlabs_agent_id,
            settings.elevenlabs_webhook_secret.get_secret_value(),
            settings.kangaroo_voice_token_seconds,
        )

        return config if config.api_key and config.agent_id and config.webhook_secret else None

    @property
    def tokens(self) -> VoiceTokens:
        return VoiceTokens(self.webhook_secret)

    def webhook_secret_matches(self, given: str | None) -> bool:
        # Bytes, because compare_digest raises on non-ASCII text.
        return given is not None and hmac.compare_digest(
            given.encode(), self.webhook_secret.encode()
        )


async def signed_url(config: VoiceConfig) -> str:
    """A short-lived websocket URL for the agent, so the API key never reaches the browser."""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(
                ELEVENLABS_SIGNED_URL,
                params={"agent_id": config.agent_id},
                headers={"xi-api-key": config.api_key},
            )
            response.raise_for_status()

            return response.json()["signed_url"]
    except (httpx.HTTPError, KeyError, ValueError) as error:
        raise VoiceUnavailableError("ElevenLabs didn't give a session URL.") from error


def _short(text: str) -> str:
    text = " ".join(text.split())

    return text if len(text) <= SPOKEN_LIMIT else text[: SPOKEN_LIMIT - 1].rstrip() + "…"


def can_use_voice(evaluation: EvaluationRecord) -> bool:
    """Only settled runs waiting for a reviewer; unsettled ones need the card's outcome picker."""
    return (
        evaluation.status == "completed"
        and evaluation.review_status == "pending"
        and evaluation.verdict != Verdict.NEEDS_REVIEW
    )


def spoken_variables(
    evaluation: EvaluationRecord, candidate_action: str, approver: str, token: str
) -> dict[str, str]:
    """`approver` is one name, or several joined as "Tom or Priya"."""
    """What the agent says, kept short because spoken characters cost credits."""
    action = evaluation.proposed_action
    result = "No policy problem found." if evaluation.label == "none" else evaluation.rationale

    return {
        "approver_name": approver,
        "proposer": " and ".join(evaluation.proposers) or "Someone",
        "action": _short(candidate_action),
        "summary": _short(f"{action.summary} {result}" if action else result),
        "session_token": token,
    }
