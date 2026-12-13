"""Live meeting routes: start a replayed meeting, read it, and follow it as it happens."""

import asyncio
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, status
from sse_starlette import EventSourceResponse, ServerSentEvent

from kangaroo.ai.agents.runner import CaseNotFoundError
from kangaroo.api.schemas import Health, MeetingStarted, NewSegment, StartLiveMeeting, StartMeeting
from kangaroo.api.services import ServicesDep
from kangaroo.live.meetings import (
    MeetingClosedError,
    MeetingNotFoundError,
    MeetingService,
    MeetingState,
)
from kangaroo.models.case import Segment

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


@router.post("/meetings/live", status_code=status.HTTP_201_CREATED)
async def start_live_meeting(body: StartLiveMeeting, svc: ServicesDep) -> MeetingStarted:
    try:
        meeting_id = await svc.meetings.start_live(body.evidence_case_id)
    except CaseNotFoundError as error:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"No case {body.evidence_case_id}."
        ) from error

    return MeetingStarted(meeting_id=meeting_id)


@router.post("/meetings/{meeting_id}/segments", status_code=status.HTTP_201_CREATED)
async def add_segment(meeting_id: str, body: NewSegment, svc: ServicesDep) -> Segment:
    try:
        return svc.meetings.push(meeting_id, body.speaker, body.text)
    except MeetingNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No meeting {meeting_id}.") from error
    except MeetingClosedError as error:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This meeting isn't taking live speech."
        ) from error


@router.post("/meetings/{meeting_id}/end")
async def end_meeting(meeting_id: str, svc: ServicesDep) -> Health:
    try:
        svc.meetings.end(meeting_id)
    except MeetingNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No meeting {meeting_id}.") from error
    except MeetingClosedError as error:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This meeting isn't taking live speech."
        ) from error

    return Health(ok=True)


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
