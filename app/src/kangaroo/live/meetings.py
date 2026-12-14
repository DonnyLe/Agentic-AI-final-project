"""Runs a live meeting: transcript in, actions detected, runs started, approval prompts out.

A meeting keeps an ordered list of events (segments heard, actions detected, checks started,
prompts ready). The UI replays and follows that list. Detected actions become ordinary cases
and runs, so approval uses the same review code as the reviewer's queue.
"""

import asyncio
import logging
import uuid
from collections.abc import Sequence
from datetime import date
from typing import Literal

from pydantic import BaseModel, JsonValue

from kangaroo.ai.agents.runner import CaseNotFoundError, RunService
from kangaroo.ai.llm import ModelProvider
from kangaroo.db.records import EvaluationRecord, StoredCase
from kangaroo.db.repository import Repository
from kangaroo.live.board import (
    BLANK_BOARD_ID,
    Participant,
    blank_case,
    board_evidence,
    filed_tickets,
)
from kangaroo.live.detector import detect_actions
from kangaroo.live.source import QueueSource, ReplaySource, TranscriptSource
from kangaroo.models.case import Case, Segment
from kangaroo.voice import can_use_voice

logger = logging.getLogger(__name__)

MAX_MEETINGS = 50

type MeetingStatus = Literal["running", "done", "failed"]
type EventKind = Literal[
    "segment", "detected", "checking", "prompt", "settled", "run_failed", "notice", "done", "failed"
]


class MeetingNotFoundError(LookupError):
    pass


class MeetingClosedError(RuntimeError):
    """The meeting isn't taking live speech: it's a replay, or it already ended."""


class MeetingEvent(BaseModel):
    seq: int
    kind: EventKind
    data: dict[str, JsonValue]


class MeetingState(BaseModel):
    id: str
    source_case_id: str
    status: MeetingStatus
    events: list[MeetingEvent]


class MeetingService:
    def __init__(
        self,
        repo: Repository,
        runs: RunService,
        models: ModelProvider,
        detect_every: int = 3,
        window: int = 12,
        poll_seconds: float = 0.2,
        run_timeout_seconds: float = 900,
    ) -> None:
        self.repo = repo
        self.runs = runs
        self.models = models
        self.detect_every = detect_every
        self.window = window
        self.poll_seconds = poll_seconds
        self.run_timeout_seconds = run_timeout_seconds
        self._meetings: dict[str, MeetingState] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._live: dict[str, QueueSource] = {}
        # The runs each meeting started, for the tickets they filed (blank boards).
        self._runs: dict[str, list[uuid.UUID]] = {}
        # Who is at the laptop of each live meeting, with their roles.
        self._people: dict[str, list[Participant]] = {}
        # Picking a case ID and saving the case must not interleave between meetings.
        self._case_lock = asyncio.Lock()

    async def start_replay(self, source_case_id: str, delay_seconds: float = 2.0) -> str:
        """Replay a stored case's transcript as a live meeting. Its evidence stands in for
        the team's roster and tickets, which a real meeting would look up."""
        stored = await self.repo.get_case(source_case_id)

        if stored is None:
            raise CaseNotFoundError(source_case_id)

        source = ReplaySource(stored.case.content.segments, delay_seconds)

        return self.start(stored, source)

    async def start_live(
        self, evidence_case_id: str | None = None, participants: Sequence[Participant] = ()
    ) -> str:
        """A meeting fed by `push`. The roster and tickets come from a stored case, standing
        in for the team's systems, or with no case from a blank board that fills up with
        the tickets filed during the meeting. The date and type describe the live meeting."""
        meeting_id = uuid.uuid4().hex[:12]
        self._people[meeting_id] = list(participants)

        if evidence_case_id is None:
            source = QueueSource()
            self._live[meeting_id] = source

            return self.start(blank_case(meeting_id), source, meeting_id)

        stored = await self.repo.get_case(evidence_case_id)

        if stored is None:
            raise CaseNotFoundError(evidence_case_id)

        today = date.today()
        content = stored.case.content.model_copy(
            update={
                "meeting_id": f"LIVE-{meeting_id}",
                "meeting_type": "live",
                "meeting_date": today,
                "meeting_weekday": today.strftime("%A"),
            }
        )
        live = stored.model_copy(
            update={"case": stored.case.model_copy(update={"content": content})}
        )
        source = QueueSource()
        self._live[meeting_id] = source

        return self.start(live, source, meeting_id)

    def push(self, meeting_id: str, speaker: str, text: str) -> Segment:
        return self._open_source(meeting_id).add(speaker, text)

    def set_participants(self, meeting_id: str, participants: Sequence[Participant]) -> None:
        """People join or change role mid-meeting; later detections use the new list."""
        self._open_source(meeting_id)
        self._people[meeting_id] = list(participants)

    def end(self, meeting_id: str) -> None:
        self._open_source(meeting_id).close()

    def _open_source(self, meeting_id: str) -> QueueSource:
        meeting = self._meetings.get(meeting_id)

        if meeting is None:
            raise MeetingNotFoundError(meeting_id)

        source = self._live.get(meeting_id)

        if source is None or source.closed or meeting.status != "running":
            raise MeetingClosedError(meeting_id)

        return source

    def start(self, stored: StoredCase, source: TranscriptSource, meeting_id: str = "") -> str:
        meeting = MeetingState(
            id=meeting_id or uuid.uuid4().hex[:12],
            source_case_id=stored.case.id,
            status="running",
            events=[],
        )
        self._meetings[meeting.id] = meeting

        while len(self._meetings) > MAX_MEETINGS:
            evicted = next(iter(self._meetings))
            del self._meetings[evicted]
            self._live.pop(evicted, None)
            self._runs.pop(evicted, None)
            self._people.pop(evicted, None)

        task = asyncio.create_task(self._run(meeting, stored, source))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

        return meeting.id

    def get(self, meeting_id: str) -> MeetingState | None:
        return self._meetings.get(meeting_id)

    def has_run(self, meeting_id: str, evaluation_id: uuid.UUID) -> bool:
        return evaluation_id in self._runs.get(meeting_id, [])

    async def board(self, meeting_id: str) -> list[dict[str, JsonValue]]:
        """Tickets filed by this meeting's approved runs, oldest first."""
        tickets: list[dict[str, JsonValue]] = []

        for evaluation_id in self._runs.get(meeting_id, []):
            tickets.extend(filed_tickets(await self.repo.list_actions(evaluation_id)))

        return tickets

    async def wait_all(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def shutdown(self) -> None:
        for task in list(self._tasks):
            task.cancel()

        await self.wait_all()

    @staticmethod
    def _emit(meeting: MeetingState, kind: EventKind, **data: JsonValue) -> None:
        meeting.events.append(MeetingEvent(seq=len(meeting.events) + 1, kind=kind, data=data))

    async def _run(
        self, meeting: MeetingState, stored: StoredCase, source: TranscriptSource
    ) -> None:
        heard: list[Segment] = []
        known: list[str] = []
        watchers: list[asyncio.Task[None]] = []
        since_detection = 0
        # One detection pass at a time, in the background: a slow or rate-limited model must
        # never hold up the transcript. Lines heard meanwhile go to the next pass.
        detecting: asyncio.Task[None] | None = None

        try:
            async for segment in source.segments():
                heard.append(segment)
                since_detection += 1
                self._emit(meeting, "segment", **segment.model_dump())

                if since_detection >= self.detect_every and (detecting is None or detecting.done()):
                    since_detection = 0
                    detecting = asyncio.create_task(
                        self._detect_safely(meeting, stored, list(heard), known, watchers)
                    )

            if detecting is not None:
                await detecting

            if since_detection:
                await self._detect_safely(meeting, stored, heard, known, watchers)

            await asyncio.gather(*watchers)
            meeting.status = "done"
            self._emit(meeting, "done")
        except asyncio.CancelledError:
            self._cancel([detecting, *watchers] if detecting else watchers)
            raise
        except Exception as error:
            logger.exception("meeting %s failed", meeting.id)
            self._cancel([detecting, *watchers] if detecting else watchers)
            meeting.status = "failed"
            self._emit(meeting, "failed", message=f"{type(error).__name__}: {error}")

    @staticmethod
    def _cancel(watchers: list[asyncio.Task[None]]) -> None:
        for watcher in watchers:
            watcher.cancel()

    async def _detect_safely(
        self,
        meeting: MeetingState,
        stored: StoredCase,
        heard: Sequence[Segment],
        known: list[str],
        watchers: list[asyncio.Task[None]],
    ) -> None:
        """One bad detection pass (a flaky model, a full queue) shouldn't end the meeting."""
        try:
            await self._detect(meeting, stored, heard, known, watchers)
        except Exception as error:
            logger.warning("meeting %s: detection failed", meeting.id, exc_info=True)
            self._emit(meeting, "notice", message=f"Couldn't check the last lines: {error}")

    async def _detect(
        self,
        meeting: MeetingState,
        stored: StoredCase,
        heard: Sequence[Segment],
        known: list[str],
        watchers: list[asyncio.Task[None]],
    ) -> None:
        recent = list(heard[-self.window :])

        for found in await detect_actions(self.models, recent, known):
            action = found.candidate_action
            known.append(action)
            update: dict[str, object] = {"segments": recent, "candidate_action": action}

            if stored.case.id == BLANK_BOARD_ID:
                update["evidence"] = board_evidence(
                    self._people.get(meeting.id, []),
                    heard,
                    await self.board(meeting.id),
                    action,
                )

            content = stored.case.content.model_copy(update=update)

            async with self._case_lock:
                case = Case(id=await self.repo.next_custom_case_id(), content=content)
                await self.repo.upsert_cases([case], source="custom")

            self._emit(meeting, "detected", case_id=case.id, action=action)

            evaluation_id = await self.runs.start(case.id, queue=True)
            self._runs.setdefault(meeting.id, []).append(evaluation_id)
            self._emit(
                meeting,
                "checking",
                case_id=case.id,
                action=action,
                evaluation_id=str(evaluation_id),
            )
            # Tracked at once, so a later failure can't orphan it or lose its prompt.
            watchers.append(asyncio.create_task(self._watch(meeting, evaluation_id, case, action)))

    async def _watch(
        self, meeting: MeetingState, evaluation_id: uuid.UUID, case: Case, action: str
    ) -> None:
        """Wait for the run, then say whether someone needs to approve it."""
        base = {"evaluation_id": str(evaluation_id), "case_id": case.id, "action": action}

        try:
            evaluation = await self._finished(evaluation_id)
        except TimeoutError:
            self._emit(meeting, "run_failed", message="The check timed out.", **base)

            return
        except Exception as error:
            logger.warning(
                "meeting %s: lost track of run %s", meeting.id, evaluation_id, exc_info=True
            )
            self._emit(meeting, "run_failed", message=f"Lost track of the check: {error}", **base)

            return

        if evaluation is None or evaluation.status != "completed":
            error = evaluation.error if evaluation and evaluation.error else "The check failed."
            self._emit(meeting, "run_failed", message=error, **base)
        elif evaluation.review_status == "pending":
            self._emit(
                meeting,
                "prompt",
                label=evaluation.label,
                summary=evaluation.proposed_action.summary if evaluation.proposed_action else "",
                proposers=list(evaluation.proposers),
                voice_ok=can_use_voice(evaluation),
                **base,
            )
        else:
            self._emit(meeting, "settled", label=evaluation.label, **base)

    async def _finished(self, evaluation_id: uuid.UUID) -> EvaluationRecord | None:
        async with asyncio.timeout(self.run_timeout_seconds):
            while True:
                evaluation = await self.repo.get_evaluation(evaluation_id)

                if evaluation is not None and evaluation.status != "running":
                    return evaluation

                await asyncio.sleep(self.poll_seconds)
