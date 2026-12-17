"""Voice approvals: an ElevenLabs agent in the approver's browser records the decision
through the meeting page's `record_decision` client tool.

Architecture
------------
    [app.py create_app()] --> VoiceConfig.from_settings() --> app.state.voice  (None = off)

    [api/routes/voice.py: POST /api/voice/session]
          |
          +--> can_use_voice()        (also live/meetings.py _outcome_event(): voice_ok)
          +--> signed_url() --(httpx GET, xi-api-key)--> [ElevenLabs API]
          |        raises VoiceUnavailableError on failure
          +--> spoken_variables() --> _short()   (dynamic variables the agent speaks)
          v
    [browser] opens the signed URL; the agent calls `record_decision` on the page
"""

from dataclasses import dataclass

import httpx

from kangaroo.config import Settings
from kangaroo.db.records import EvaluationRecord
from kangaroo.models.decision import Verdict

ELEVENLABS_SIGNED_URL = "https://api.elevenlabs.io/v1/convai/conversation/get-signed-url"
SPOKEN_LIMIT = 220


class VoiceUnavailableError(RuntimeError):
    """ElevenLabs couldn't be reached or refused the request."""


@dataclass(frozen=True)
class VoiceConfig:
    api_key: str
    agent_id: str

    @classmethod
    def from_settings(cls, settings: Settings) -> "VoiceConfig | None":
        """None unless ElevenLabs is fully configured; voice stays off, cards still work."""
        config = cls(settings.elevenlabs_api_key.get_secret_value(), settings.elevenlabs_agent_id)

        return config if config.api_key and config.agent_id else None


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
    evaluation: EvaluationRecord, candidate_action: str, approver: str
) -> dict[str, str]:
    """What the agent says, kept short because spoken characters cost credits.

    `approver` is one name, or several joined as "Tom or Priya".
    """
    action = evaluation.proposed_action
    result = "No policy problem found." if evaluation.label == "none" else evaluation.rationale

    return {
        "approver_name": approver,
        "proposer": " and ".join(evaluation.proposers) or "Someone",
        "action": _short(candidate_action),
        "summary": _short(f"{action.summary} {result}" if action else result),
    }
