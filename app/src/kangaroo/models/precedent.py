"""Past decisions, retrieved by meaning and shown to the adjudicator."""

from typing import Literal

from pydantic import BaseModel

# seed: a team-reviewed starting decision; agent: an unreviewed agent decision;
# approved / corrected: a reviewer approved the agent's outcome or chose another one.
type PrecedentSource = Literal["seed", "agent", "approved", "corrected"]

# Whose memory a run reads and adds to when the request names no user.
DEFAULT_USER = "default"


class Precedent(BaseModel):
    case_id: str
    description: str
    outcome: str
    rule_ids: list[str]
    reason: str
    source: PrecedentSource
    # Cosine similarity to the case being decided; set by search only.
    similarity: float | None = None
