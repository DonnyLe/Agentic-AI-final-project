"""Live meeting routes: start a replayed meeting, read it, and follow it as it happens."""

import asyncio
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, status
from sse_starlette import EventSourceResponse, ServerSentEvent

from kangaroo.ai.agents.runner import CaseNotFoundError
from kangaroo.api.schemas import MeetingStarted, StartMeeting
from kangaroo.api.services import ServicesDep
from kangaroo.live.meetings import MeetingService, MeetingState

SSE_POLL_SECONDS = 0.25

router = APIRouter(tags=["meetings"])


def _meeting(meetings: MeetingService, meeting_id: str) -> MeetingState:
    meeting = meetings.get(meeting_id)

    if meeting is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No meeting {meeting_id}.")

    return meeting


@router.post("/meetings", status_code=status.HTTP_201_CREATED)
async def start_meeting(body: StartMeeting, svc: ServicesDep) -> MeetingStarted:
    try:
        meeting_id = await svc.meetings.start_replay(body.case_id, body.delay_seconds)
    except CaseNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No case {body.case_id}.") from error

    return MeetingStarted(meeting_id=meeting_id)


@router.get("/meetings/{meeting_id}")
async def get_meeting(meeting_id: str, svc: ServicesDep) -> MeetingState:
    return _meeting(svc.meetings, meeting_id)


@router.get("/meetings/{meeting_id}/events")
async def meeting_events(
    meeting_id: str,
    svc: ServicesDep,
    after: int = 0,
    last_event_id: Annotated[int | None, Header()] = None,
) -> EventSourceResponse:
    meeting = _meeting(svc.meetings, meeting_id)
    seen = last_event_id if last_event_id is not None else after

    async def events() -> AsyncIterator[ServerSentEvent]:
        nonlocal seen

        while True:
            finished = meeting.status != "running"

            for event in meeting.events[seen:]:
                seen = event.seq
                yield ServerSentEvent(
                    id=str(event.seq), event=event.kind, data=event.model_dump_json()
                )

            if finished:
                return

            await asyncio.sleep(SSE_POLL_SECONDS)

    return EventSourceResponse(events(), ping=15)
