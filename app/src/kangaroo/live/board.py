"""A blank ticket board for live meetings: it starts empty and fills with the tickets
approved during the meeting, so a later proposal can find them as duplicates.

Architecture
------------
    [live/meetings.py: MeetingService]
       |
       +--> blank_case() --> live_fields()       start_live() with no evidence case
       +--> live_fields()                        _as_live(): a stored case, held today
       +--> filed_tickets() --> filed_ticket()   board(): FILE_TICKET ActionRecords -> Ticket
       +--> board_evidence()                     _case_for_action() on the blank board
               |
               +--> roster_of() --> source.speaker_id()   (declared + heard people)
               +--> words() [ai/tools/evidence.py]   keyword overlap with tickets
                                                     --> duplicate_search

    Participant is also the request shape in [api/schemas.py] / [api/routes/meetings.py].
"""

from collections.abc import Sequence
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, JsonValue, StringConstraints

from kangaroo.ai.tools.evidence import words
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
    # Where calendar holds invite them, and whose busy/free blocks are checked. Optional.
    email: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, max_length=254, pattern=r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$"
        ),
    ] = ""


def live_fields(meeting_id: str) -> dict[str, object]:
    """The case fields that describe a live meeting held today."""
    today = date.today()

    return {
        "meeting_id": f"LIVE-{meeting_id}",
        "meeting_type": "live",
        "meeting_date": today,
        "meeting_weekday": today.strftime("%A"),
    }


def blank_case(meeting_id: str, timezone: str | None = None) -> StoredCase:
    content = CaseContent.model_validate(
        {
            **live_fields(meeting_id),
            "meeting_timezone": timezone,
            "segments": [],
            "candidate_action": "",
            "evidence": {},
        }
    )

    return StoredCase(case=Case(id=BLANK_BOARD_ID, content=content), source="custom", golden=None)


class Ticket(BaseModel):
    id: str
    # The FILE_TICKET ActionRecord behind it: what the fixer agent's status is keyed by.
    action_id: int
    title: str
    description: str
    status: str = "open"
    filed_by_approval_of: str


def filed_ticket(record: ActionRecord) -> Ticket:
    return Ticket(
        id=f"TCK-{record.id}",
        action_id=record.id,
        title=record.title,
        description=record.body,
        filed_by_approval_of=record.authorized_by,
    )


def filed_tickets(records: Sequence[ActionRecord]) -> list[Ticket]:
    return [filed_ticket(r) for r in records if r.operation == Operation.FILE_TICKET.value]


def roster_of(
    participants: Sequence[Participant], heard: Sequence[Segment]
) -> dict[str, JsonValue]:
    """The participants declared at the laptop, plus anyone else heard (role not recorded)."""
    roster: dict[str, JsonValue] = {
        speaker_id(p.name): {
            "name": p.name,
            "role": p.role,
            "component": p.owns or None,
            "owner_of": p.owns or None,
            **({"email": p.email} if p.email else {}),
        }
        for p in participants
    }

    for segment in heard:
        roster.setdefault(segment.speaker_id, {"name": segment.speaker, "role": "not recorded"})

    return roster


def board_evidence(
    participants: Sequence[Participant],
    heard: Sequence[Segment],
    tickets: list[Ticket],
    action: str,
    live_calendar: bool = False,
) -> dict[str, JsonValue]:
    """Evidence for one detected action: who is in the meeting, and what's on the board."""
    roster = roster_of(participants, heard)
    wanted = words(action)
    matches = [t.id for t in tickets if len(wanted & words(f"{t.title} {t.description}")) >= 2]
    found = f": {', '.join(matches)}" if matches else ""
    count = "1 open ticket" if len(tickets) == 1 else f"{len(tickets)} open tickets"

    return {
        "roster": roster,
        "tickets": [t.model_dump() for t in tickets],
        "duplicate_search": (
            f"Searched the team board ({count}) by keyword: {len(matches)} possible matches{found}."
        ),
        # Calendar holds check the host's real Google Calendar instead of a snapshot.
        **({"live_calendar": True} if live_calendar else {}),
    }
