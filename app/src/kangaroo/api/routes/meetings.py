"""Live meeting routes: start a replayed meeting, read it, and follow it as it happens."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Body, Header, HTTPException, status
from pydantic import JsonValue
from sse_starlette import EventSourceResponse, ServerSentEvent

from kangaroo.ai.agents.runner import CaseNotFoundError
from kangaroo.api.schemas import (
    Health,
    MeetingStarted,
    NewReview,
    NewSegment,
    StartLiveMeeting,
    StartMeeting,
)
from kangaroo.api.services import Services, ServicesDep
from kangaroo.db.records import ReviewRecord
from kangaroo.live.approvers import Approvers, load_approvers
from kangaroo.live.board import Participant
from kangaroo.live.meetings import (
    MeetingClosedError,
    MeetingNotFoundError,
    MeetingService,
    MeetingState,
)
from kangaroo.models.case import Segment
from kangaroo.review import ReviewError, same_person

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
        meeting_id = await svc.meetings.start_live(body.evidence_case_id, body.participants)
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


@router.put("/meetings/{meeting_id}/participants")
async def set_participants(
    meeting_id: str, body: Annotated[list[Participant], Body(max_length=20)], svc: ServicesDep
) -> Health:
    try:
        svc.meetings.set_participants(meeting_id, body)
    except MeetingNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No meeting {meeting_id}.") from error
    except MeetingClosedError as error:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This meeting isn't taking live speech."
        ) from error

    return Health(ok=True)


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


@router.get("/meetings/{meeting_id}/board")
async def get_board(meeting_id: str, svc: ServicesDep) -> list[dict[str, JsonValue]]:
    _meeting(svc.meetings, meeting_id)

    return await svc.meetings.board(meeting_id)


async def _meeting_run(svc: Services, meeting_id: str, evaluation_id: uuid.UUID) -> Approvers:
    _meeting(svc.meetings, meeting_id)
    evaluation = await svc.repo.get_evaluation(evaluation_id)

    if evaluation is None or not svc.meetings.has_run(meeting_id, evaluation_id):
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"No run {evaluation_id} in meeting {meeting_id}."
        )

    return await load_approvers(svc.repo, evaluation)


@router.get("/meetings/{meeting_id}/runs/{evaluation_id}/approvers")
async def get_approvers(meeting_id: str, evaluation_id: uuid.UUID, svc: ServicesDep) -> Approvers:
    """Who the policy lets decide this run, named from the meeting's roster."""
    return await _meeting_run(svc, meeting_id, evaluation_id)


@router.post(
    "/meetings/{meeting_id}/runs/{evaluation_id}/decision", status_code=status.HTTP_201_CREATED
)
async def decide(
    meeting_id: str, evaluation_id: uuid.UUID, body: NewReview, svc: ServicesDep
) -> ReviewRecord:
    """The meeting room's approve or reject: like the review queue's, but only for someone the
    policy lets decide (an engineer for a ticket, an attendee for a hold, the owner for a PR)."""
    approvers = await _meeting_run(svc, meeting_id, evaluation_id)

    if not approvers.allows(body.reviewer):
        if any(same_person(body.reviewer, p) for p in approvers.proposers):
            detail = f"{body.reviewer} proposed this action and can't decide it."
        else:
            detail = f"{body.reviewer} can't decide this. It needs {approvers.rule}."

        raise HTTPException(status.HTTP_409_CONFLICT, detail)

    try:
        if body.decision == "approve":
            return await svc.reviews.approve(evaluation_id, body.reviewer, body.note)

        if body.outcome is None:
            # A spoken reject has no outcome picker: it declines, and records no correction.
            return await svc.reviews.decline(evaluation_id, body.reviewer, body.note)

        return await svc.reviews.reject(evaluation_id, body.reviewer, body.note, body.outcome)
    except ReviewError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error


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
