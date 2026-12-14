"""A blank ticket board for live meetings that don't borrow a stored case's team systems.

The board starts empty. Tickets an approver files during the meeting land on it, so a later
proposal sees them (a repeat proposal is a duplicate to link, not a second ticket). The roster
is the participants declared at the laptop, with the role each picked, plus anyone else who has
spoken (role not recorded).
"""

import re
from collections.abc import Sequence
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, JsonValue, StringConstraints

from kangaroo.db.records import ActionRecord, StoredCase
from kangaroo.live.source import speaker_id
from kangaroo.models.case import Case, CaseContent, Segment
from kangaroo.models.decision import Operation

BLANK_BOARD_ID = "BLANK"

type Role = Literal["engineer", "designer", "product manager", "other"]


class Participant(BaseModel):
    """Someone at the meeting laptop, in the roster shape stored cases use."""

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    role: Role
    # The component this person owns, if any (who may approve a code change there, T4).
    owns: Annotated[str, StringConstraints(strip_whitespace=True, max_length=64)] = ""


def blank_case(meeting_id: str) -> StoredCase:
    today = date.today()
    content = CaseContent(
        meeting_id=f"LIVE-{meeting_id}",
        meeting_type="live",
        meeting_date=today,
        meeting_weekday=today.strftime("%A"),
        meeting_timezone=None,
        segments=[],
        candidate_action="",
        evidence={},
    )

    return StoredCase(case=Case(id=BLANK_BOARD_ID, content=content), source="custom", golden=None)


def filed_ticket(record: ActionRecord) -> dict[str, JsonValue]:
    return {
        "id": f"TCK-{record.id}",
        "title": record.title,
        "description": record.body,
        "status": "open",
        "filed_by_approval_of": record.authorized_by,
    }


def filed_tickets(records: Sequence[ActionRecord]) -> list[dict[str, JsonValue]]:
    return [filed_ticket(r) for r in records if r.operation == Operation.FILE_TICKET.value]


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2}


def roster_of(
    participants: Sequence[Participant], heard: Sequence[Segment]
) -> dict[str, JsonValue]:
    roster: dict[str, JsonValue] = {
        speaker_id(p.name): {
            "name": p.name,
            "role": p.role,
            "component": p.owns or None,
            "owner_of": p.owns or None,
        }
        for p in participants
    }

    for segment in heard:
        roster.setdefault(segment.speaker_id, {"name": segment.speaker, "role": "not recorded"})

    return roster


def board_evidence(
    participants: Sequence[Participant],
    heard: Sequence[Segment],
    tickets: list[dict[str, JsonValue]],
    action: str,
) -> dict[str, JsonValue]:
    """Evidence for one detected action: who is in the meeting, and what's on the board."""
    roster = roster_of(participants, heard)
    wanted = _words(action)
    matches = [
        str(t["id"])
        for t in tickets
        if len(wanted & _words(f"{t.get('title', '')} {t.get('description', '')}")) >= 2
    ]
    found = f": {', '.join(matches)}" if matches else ""
    count = "1 open ticket" if len(tickets) == 1 else f"{len(tickets)} open tickets"

    return {
        "roster": roster,
        "tickets": list(tickets),
        "duplicate_search": (
            f"Searched the team board ({count}) by keyword: {len(matches)} possible matches{found}."
        ),
    }
