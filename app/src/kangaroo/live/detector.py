"""Finds follow-up actions that someone proposes during a meeting, as it happens.

Architecture
------------
    [live/meetings.py: MeetingService._detect()]
                 |  (recent segments, known actions)
                 v
    detect_actions() --> detector_messages()   (system prompt + UNTRUSTED, transcript)
          |
          +--> structured_call(models.for_role(Role.DETECTOR), DetectorOutput) --> [LLM]
          +--> normalize()   drop blanks and repeats of `known`
          v
    list[DetectedAction] --> back to MeetingService
"""

import logging
from collections.abc import Sequence

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from kangaroo.ai.agents.prompts import UNTRUSTED
from kangaroo.ai.llm import ModelProvider, structured_call
from kangaroo.config import Role
from kangaroo.models.case import Segment

logger = logging.getLogger(__name__)

# Share of a quote's words that must appear in one transcript line for it to count as found.
# Loose on purpose: speech transcripts are messy and models trim or reorder a few words.
QUOTE_MATCH = 0.8


class DetectedAction(BaseModel):
    candidate_action: str = Field(
        description="One imperative sentence naming the target, e.g. "
        "'File a defect ticket for the invoice PDF job stuck in running'."
    )
    quote: str = Field(
        default="",
        description="The words, copied exactly from one transcript line, where someone "
        "proposes or agrees to this action.",
    )


class DetectorOutput(BaseModel):
    actions: list[DetectedAction] = Field(
        default_factory=list,
        description="Only new actions someone actually proposes or agrees to. Empty if none.",
    )


def normalize(action: str) -> str:
    """Compare actions ignoring case, punctuation and spacing."""
    return " ".join("".join(c for c in action.lower() if c.isalnum() or c.isspace()).split())


def quoted_in(quote: str, segments: Sequence[Segment]) -> list[str]:
    """IDs of the lines that contain `quote`; empty when the transcript doesn't say it.

    The check runs in code, so an action the model made up never becomes a case.
    """
    words = normalize(quote).split()

    if not words:
        return []

    found: list[str] = []

    for segment in segments:
        text = normalize(segment.text)
        said = set(text.split())

        if " ".join(words) in text or sum(w in said for w in words) >= QUOTE_MATCH * len(words):
            found.append(segment.segment_id)

    return found


def detector_messages(segments: Sequence[Segment], known: Sequence[str]) -> list:
    transcript = "\n".join(f"[{s.segment_id}] {s.speaker}: {s.text}" for s in segments)
    listed = "\n".join(f"- {action}" for action in known) or "(none yet)"

    return [
        SystemMessage(
            "You listen to a live team meeting for Kangaroo, which checks follow-up actions "
            "against a team policy before they happen. Find concrete actions that someone "
            "proposes or agrees to that Kangaroo could carry out on team systems: filing or "
            "linking a ticket, opening a draft pull request, creating a calendar hold, saving a "
            "note or fix plan, or asking for clarification. Write each as one imperative "
            "sentence that names its target, and quote the words from the transcript line where "
            "it is proposed or agreed to. List only actions the transcript shows; an action "
            "with no line to quote is not one. Do not return actions already listed under "
            "<known_actions>, even if reworded. Return an empty list when there is nothing new. "
            + UNTRUSTED
        ),
        HumanMessage(
            f"<known_actions>\n{listed}\n</known_actions>\n\n"
            f"<transcript>\n{transcript}\n</transcript>"
        ),
    ]


async def detect_actions(
    models: ModelProvider, segments: Sequence[Segment], known: Sequence[str]
) -> list[DetectedAction]:
    """New actions in the recent transcript, without blanks, repeats of `known`, or actions
    whose quote isn't in `segments`."""
    result = await structured_call(
        models.for_role(Role.DETECTOR), DetectorOutput, detector_messages(segments, known)
    )
    seen = {normalize(action) for action in known}
    found: list[DetectedAction] = []

    for action in result.actions:
        text = " ".join(action.candidate_action.split())

        if not text or normalize(text) in seen:
            continue

        if not quoted_in(action.quote, segments):
            logger.info("dropped an action the transcript doesn't show: %r", text)
            continue

        seen.add(normalize(text))
        found.append(DetectedAction(candidate_action=text, quote=action.quote.strip()))

    return found
