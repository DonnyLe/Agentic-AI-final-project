"""Run routes: start runs and batches, stream traces, list and review evaluations.

Architecture
------------
    [app.py] mounts router under /api (require_token); handlers get svc via ServicesDep
    and, where marked (u), the X-User-Id user via UserIdDep [api/user.py].

    POST /runs (u)        start_run() ----------> svc.runs.start(case_id, user_id)
                                                    404 CaseNotFoundError, 429 TooManyRunsError
    POST /batch-eval (u)  start_batch() --------> svc.repo.get_case() per id (404 if any
                                                    missing) --> svc.runs.start(queue=True)
    GET  /runs/{id}       get_run() ------------> svc.repo.get_evaluation(), list_trace(),
                                                    list_reviews(), list_actions()
    GET  /runs/{id}/events  run_events() --> events() SSE loop, every SSE_POLL_SECONDS:
                              repo.get_evaluation() --> repo.list_trace(after_seq)
                              --> "trace" events --> "done" once status != "running"
    GET  /evaluations     list_evaluations() ---> svc.repo.list_evaluations()
    GET  /precedents (u)  list_precedents() ----> svc.repo.list_precedents(user_id)
    POST /evaluations/{id}/reviewer-decision
                          add_review() ---------> svc.reviews.approve() | .reject()
                                                    [review.py]; ReviewError --> 409

    svc.runs = RunService [ai/agents/runner.py]; svc.repo = Repository --> [Postgres]
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query, status
from sse_starlette import EventSourceResponse, ServerSentEvent

from kangaroo.ai.agents.runner import CaseNotFoundError, TooManyRunsError
from kangaroo.api.schemas import (
    BatchStarted,
    NewReview,
    RunDetail,
    RunStarted,
    StartBatch,
    StartRun,
)
from kangaroo.api.services import ServicesDep
from kangaroo.api.user import UserIdDep
from kangaroo.db.records import EvaluationRecord, ReviewRecord
from kangaroo.models.decision import ReviewStatus
from kangaroo.models.precedent import Precedent
from kangaroo.review import ReviewError

SSE_POLL_SECONDS = 0.5

router = APIRouter(tags=["runs"])


@router.post("/runs", status_code=status.HTTP_202_ACCEPTED)
async def start_run(body: StartRun, svc: ServicesDep, user_id: UserIdDep) -> RunStarted:
    """Start a run that uses, and adds to, the X-User-Id user's precedents."""
    try:
        evaluation_id = await svc.runs.start(body.case_id, user_id=user_id)
    except CaseNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No case {body.case_id}.") from error
    except TooManyRunsError as error:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(error)) from error

    return RunStarted(evaluation_id=evaluation_id)


@router.post("/batch-eval", status_code=status.HTTP_202_ACCEPTED)
async def start_batch(body: StartBatch, svc: ServicesDep, user_id: UserIdDep) -> BatchStarted:
    missing = [cid for cid in body.case_ids if await svc.repo.get_case(cid) is None]

    if missing:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown cases: {', '.join(missing)}")

    ids = [await svc.runs.start(cid, queue=True, user_id=user_id) for cid in body.case_ids]

    return BatchStarted(evaluation_ids=ids)


@router.get("/runs/{evaluation_id}")
async def get_run(evaluation_id: uuid.UUID, svc: ServicesDep) -> RunDetail:
    evaluation = await svc.repo.get_evaluation(evaluation_id)

    if evaluation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No run {evaluation_id}.")

    return RunDetail(
        evaluation=evaluation,
        trace=await svc.repo.list_trace(evaluation_id),
        reviews=await svc.repo.list_reviews(evaluation_id),
        actions=await svc.repo.list_actions(evaluation_id),
    )


@router.get("/runs/{evaluation_id}/events")
async def run_events(
    evaluation_id: uuid.UUID,
    svc: ServicesDep,
    after: int = 0,
    last_event_id: Annotated[int | None, Header()] = None,
) -> EventSourceResponse:
    if await svc.repo.get_evaluation(evaluation_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No run {evaluation_id}.")

    start_after = last_event_id if last_event_id is not None else after

    async def events() -> AsyncIterator[ServerSentEvent]:
        seen = start_after

        while True:
            # Read the status first: a run writes its whole trace before it stops running.
            evaluation = await svc.repo.get_evaluation(evaluation_id)

            for record in await svc.repo.list_trace(evaluation_id, after_seq=seen):
                seen = record.seq
                yield ServerSentEvent(
                    id=str(record.seq), event="trace", data=record.model_dump_json()
                )

            if evaluation is not None and evaluation.status != "running":
                yield ServerSentEvent(event="done", data=evaluation.model_dump_json())
                return

            await asyncio.sleep(SSE_POLL_SECONDS)

    return EventSourceResponse(events(), ping=15)


@router.get("/evaluations")
async def list_evaluations(
    svc: ServicesDep,
    case_id: str | None = None,
    review_status: ReviewStatus | None = None,
    limit: int = Query(100, le=500),
) -> list[EvaluationRecord]:
    """Runs, newest first. `review_status=pending` is the reviewer's queue."""
    return await svc.repo.list_evaluations(
        case_id=case_id, limit=limit, review_status=review_status
    )


@router.get("/precedents")
async def list_precedents(
    svc: ServicesDep, user_id: UserIdDep, limit: int = Query(200, le=500)
) -> list[Precedent]:
    """The X-User-Id user's precedents and the shared seed ones, newest first."""
    return await svc.repo.list_precedents(limit, user_id=user_id)


@router.post(
    "/evaluations/{evaluation_id}/reviewer-decision",
    status_code=status.HTTP_201_CREATED,
)
async def add_review(evaluation_id: uuid.UUID, body: NewReview, svc: ServicesDep) -> ReviewRecord:
    """Approve to run the proposed action, or reject with the correct outcome and a reason."""
    try:
        if body.decision == "approve":
            return await svc.reviews.approve(evaluation_id, body.reviewer, body.note)

        return await svc.reviews.reject(evaluation_id, body.reviewer, body.note, body.outcome or "")
    except ReviewError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
