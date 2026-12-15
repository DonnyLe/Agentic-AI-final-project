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

from collections.abc import Sequence

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from kangaroo.ai.agents.prompts import UNTRUSTED
from kangaroo.ai.llm import ModelProvider, structured_call
from kangaroo.config import Role
from kangaroo.models.case import Segment


class DetectedAction(BaseModel):
    candidate_action: str = Field(
        description="One imperative sentence naming the target, e.g. "
        "'File a defect ticket for the invoice PDF job stuck in running'."
    )


class DetectorOutput(BaseModel):
    actions: list[DetectedAction] = Field(
        default_factory=list,
        description="Only new actions someone actually proposes or agrees to. Empty if none.",
    )


def normalize(action: str) -> str:
    """Compare actions ignoring case, punctuation and spacing."""
    return " ".join("".join(c for c in action.lower() if c.isalnum() or c.isspace()).split())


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
            "sentence that names its target. Do not return actions already listed under "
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
    """New actions in the recent transcript, without blanks or repeats of `known`."""
    result = await structured_call(
        models.for_role(Role.DETECTOR), DetectorOutput, detector_messages(segments, known)
    )
    seen = {normalize(action) for action in known}
    found: list[DetectedAction] = []

    for action in result.actions:
        text = " ".join(action.candidate_action.split())

        if text and normalize(text) not in seen:
            seen.add(normalize(text))
            found.append(DetectedAction(candidate_action=text))

    return found
