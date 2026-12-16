"""Runs a meeting: transcript in, actions detected and checked as ordinary runs, prompts out.

Architecture
------------
    Starting and feeding a meeting  ([api/routes/meetings.py] calls these)
       start_replay()  ReplaySource over a stored case's transcript, plus its seed_action
       start_live()    QueueSource on blank_case() or _as_live(stored case)
           both --> _start() --(asyncio task)--> _run()   (below)
       push() / set_participants() / end() --> _open_source() --> QueueSource
       get(), has_run(): read state;  board() --> repo.list_actions() --> filed_tickets()
       [app.py shutdown] --> shutdown() --> cancels the tasks, wait_all()

    Each meeting's background task
       _run(): async for each segment in source.segments(), _emit("segment")
         |   every `detect_every` lines (one pass at a time, see _detection_due()),
         |   and once more after the source ends (just after _emit("reviewing")):
         v
       _detect_safely() --> _detect() --> detect_actions() --> [LLM, Role.DETECTOR]
         v   each new action (a replay also checks its seed_action if none were found)
       _enqueue() --> _case_for_action()   reuse the stored case, or save a new custom
         |                                 case (blank board: board_evidence() evidence)
         v   _emit("detected")
       _start_check() --> RunService.start(queue=True)  [ai/agents/runner.py]
         v   one watcher task per run
       _watch() --> _finished(): poll repo.get_evaluation() until the run stops
         --> _outcome_event() (voice_ok from can_use_voice())
         --> _emit("prompt" | "settled" | "run_failed")

    Every _emit() appends a MeetingEvent to MeetingState.events; the SSE route streams them.
"""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, JsonValue

from kangaroo.ai.agents.runner import CaseNotFoundError, RunService
from kangaroo.ai.llm import ModelProvider
from kangaroo.db.records import EvaluationRecord, StoredCase
from kangaroo.db.repository import Repository
from kangaroo.live.board import (
    BLANK_BOARD_ID,
    Participant,
    Ticket,
    blank_case,
    board_evidence,
    filed_tickets,
    live_fields,
)
from kangaroo.live.detector import detect_actions, normalize
from kangaroo.live.source import QueueSource, ReplaySource, TranscriptSource
from kangaroo.models.case import Case, Segment
from kangaroo.models.precedent import DEFAULT_USER
from kangaroo.voice import can_use_voice

logger = logging.getLogger(__name__)

MAX_MEETINGS = 50

type MeetingStatus = Literal["running", "done", "failed"]
type EventKind = Literal[
    "segment",
    "scanning",
    "scanned",
    "reviewing",
    "detected",
    "checking",
    "started",
    "prompt",
    "settled",
    "run_failed",
    "notice",
    "done",
    "failed",
]


class MeetingNotFoundError(LookupError):
    pass


class MeetingClosedError(RuntimeError):
    """The meeting isn't taking live speech: it's a replay, or it already ended."""


class MeetingEvent(BaseModel):
    seq: int
    kind: EventKind
    data: dict[str, JsonValue]
    # When it happened, so the room can show how long a step has been running.
    at: str = ""


class MeetingState(BaseModel):
    id: str
    source_case_id: str
    # Whose precedent memory the meeting's runs use.
    user_id: str = DEFAULT_USER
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
        live_calendar: bool = False,
        pause_seconds: float = 4.0,
    ) -> None:
        self.repo = repo
        self.runs = runs
        self.models = models
        self.detect_every = detect_every
        self.window = window
        self.poll_seconds = poll_seconds
        self.run_timeout_seconds = run_timeout_seconds
        # Blank-board meetings check holds against the host's Google Calendar.
        self.live_calendar = live_calendar
        # A quiet spell this long checks the lines heard since the last pass, so a proposal
        # isn't left waiting for two more lines that may never come.
        self.pause_seconds = pause_seconds
        self._meetings: dict[str, MeetingState] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._live: dict[str, QueueSource] = {}
        # The runs each meeting started, for the tickets they filed (blank boards).
        self._runs: dict[str, list[uuid.UUID]] = {}
        # Who is at the laptop of each live meeting, with their roles.
        self._people: dict[str, list[Participant]] = {}
        # Picking a case ID and saving the case must not interleave between meetings.
        self._case_lock = asyncio.Lock()

    async def start_replay(
        self, source_case_id: str, delay_seconds: float = 2.0, user_id: str = DEFAULT_USER
    ) -> str:
        """Replay a stored case's transcript; its evidence stands in for the team's systems.

        Corpus cases ship with a `candidate_action` that may never be said out loud (e.g. a
        note that records a "settled" decision). Free-form detection alone misses those, so
        replay also seeds that stored action once the transcript has finished.
        """
        stored = await self.repo.get_case(source_case_id)

        if stored is None:
            raise CaseNotFoundError(source_case_id)

        source = ReplaySource(stored.case.content.segments, delay_seconds)
        seed = " ".join(stored.case.content.candidate_action.split())

        return self._start(stored, source, user_id=user_id, seed_action=seed)

    async def start_live(
        self,
        evidence_case_id: str | None = None,
        participants: Sequence[Participant] = (),
        user_id: str = DEFAULT_USER,
        timezone: str | None = None,
    ) -> str:
        """A meeting fed by `push`, on a stored case's systems or on a blank board."""
        meeting_id = uuid.uuid4().hex[:12]
        self._people[meeting_id] = list(participants)

        if evidence_case_id is None:
            stored = blank_case(meeting_id, timezone)
        else:
            found = await self.repo.get_case(evidence_case_id)

            if found is None:
                raise CaseNotFoundError(evidence_case_id)

            stored = _as_live(found, meeting_id)

        source = QueueSource()
        self._live[meeting_id] = source

        return self._start(stored, source, meeting_id, user_id)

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

    def _start(
        self,
        stored: StoredCase,
        source: TranscriptSource,
        meeting_id: str = "",
        user_id: str = DEFAULT_USER,
        seed_action: str = "",
    ) -> str:
        meeting = MeetingState(
            id=meeting_id or uuid.uuid4().hex[:12],
            source_case_id=stored.case.id,
            user_id=user_id,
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

        task = asyncio.create_task(self._run(meeting, stored, source, seed_action=seed_action))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

        return meeting.id

    def get(self, meeting_id: str) -> MeetingState | None:
        return self._meetings.get(meeting_id)

    def has_run(self, meeting_id: str, evaluation_id: uuid.UUID) -> bool:
        return evaluation_id in self._runs.get(meeting_id, [])

    async def board(self, meeting_id: str) -> list[Ticket]:
        """Tickets filed by this meeting's approved runs, oldest first."""
        tickets: list[Ticket] = []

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
        meeting.events.append(
            MeetingEvent(
                seq=len(meeting.events) + 1,
                kind=kind,
                data=data,
                at=datetime.now(UTC).isoformat(),
            )
        )

    async def _run(
        self,
        meeting: MeetingState,
        stored: StoredCase,
        source: TranscriptSource,
        seed_action: str = "",
    ) -> None:
        heard: list[Segment] = []
        known: list[str] = []
        watchers: list[asyncio.Task[None]] = []
        since_detection = 0
        # One background pass at a time, so a slow model never holds up the transcript.
        detecting: asyncio.Task[None] | None = None

        try:
            async for segment in with_pauses(source.segments(), self.pause_seconds):
                if segment is None:
                    if since_detection and (detecting is None or detecting.done()):
                        since_detection = 0
                        detecting = asyncio.create_task(
                            self._detect_safely(meeting, stored, list(heard), known, watchers)
                        )

                    continue

                heard.append(segment)
                since_detection += 1
                self._emit(meeting, "segment", **segment.model_dump())

                if self._detection_due(since_detection, detecting):
                    since_detection = 0
                    detecting = asyncio.create_task(
                        self._detect_safely(meeting, stored, list(heard), known, watchers)
                    )

            # Speech is over, but the last detection pass (and any runs) may still be going.
            # Tell the room immediately so it doesn't look idle while the model works.
            if heard:
                self._emit(meeting, "reviewing")

            if detecting is not None:
                await detecting

            if since_detection:
                await self._detect_safely(meeting, stored, heard, known, watchers)

            # Corpus replay: if free-form detection found nothing, still check the case's
            # own candidate_action (often a note nobody said out loud as a follow-up).
            if seed_action and not known:
                await self._enqueue(meeting, stored, heard, heard, known, watchers, seed_action)

            await asyncio.gather(*watchers)
            meeting.status = "done"
            self._emit(meeting, "done")
        except asyncio.CancelledError:
            self._cancel(detecting, watchers)
            raise
        except Exception as error:
            logger.exception("meeting %s failed", meeting.id)
            self._cancel(detecting, watchers)
            meeting.status = "failed"
            self._emit(meeting, "failed", message=f"{type(error).__name__}: {error}")

    def _detection_due(self, since_detection: int, detecting: asyncio.Task[None] | None) -> bool:
        return since_detection >= self.detect_every and (detecting is None or detecting.done())

    @staticmethod
    def _cancel(detecting: asyncio.Task[None] | None, watchers: list[asyncio.Task[None]]) -> None:
        for task in [detecting, *watchers]:
            if task is not None:
                task.cancel()

    async def _detect_safely(
        self,
        meeting: MeetingState,
        stored: StoredCase,
        heard: Sequence[Segment],
        known: list[str],
        watchers: list[asyncio.Task[None]],
    ) -> None:
        """One bad detection pass (a flaky model, a full queue) shouldn't end the meeting.

        `scanning` and `scanned` bracket the detector call, so the room can show that it is
        reading the transcript, and for how long, rather than look stuck.
        """
        recent = list(heard[-self.window :])
        scan = sum(event.kind == "scanning" for event in meeting.events) + 1
        self._emit(
            meeting,
            "scanning",
            scan=scan,
            first_segment=recent[0].segment_id if recent else "",
            last_segment=recent[-1].segment_id if recent else "",
            lines=len(recent),
        )

        try:
            found = await self._detect(meeting, stored, heard, known, watchers)
        except Exception as error:
            logger.warning("meeting %s: detection failed", meeting.id, exc_info=True)
            self._emit(meeting, "scanned", scan=scan, found=0, error=str(error))
            self._emit(meeting, "notice", message=f"Couldn't check the last lines: {error}")
        else:
            self._emit(meeting, "scanned", scan=scan, found=found, error="")

    async def _detect(
        self,
        meeting: MeetingState,
        stored: StoredCase,
        heard: Sequence[Segment],
        known: list[str],
        watchers: list[asyncio.Task[None]],
    ) -> int:
        """Start a check for each new action in the recent lines; returns how many."""
        recent = list(heard[-self.window :])
        found = await detect_actions(self.models, recent, known)
        logger.info(
            "meeting %s: detection on %d recent / %d heard segments -> %d action(s)",
            meeting.id,
            len(recent),
            len(heard),
            len(found),
        )
        started = 0

        for item in found:
            if await self._enqueue(
                meeting, stored, recent, heard, known, watchers, item.candidate_action
            ):
                started += 1

        return started

    async def _enqueue(
        self,
        meeting: MeetingState,
        stored: StoredCase,
        recent: Sequence[Segment],
        heard: Sequence[Segment],
        known: list[str],
        watchers: list[asyncio.Task[None]],
        action: str,
    ) -> bool:
        """Save the case for one new action and start its check; False for a blank or repeat."""
        text = " ".join(action.split())

        if not text or normalize(text) in {normalize(a) for a in known}:
            return False

        known.append(text)
        case = await self._case_for_action(meeting, stored, list(recent), heard, text)
        self._emit(meeting, "detected", case_id=case.id, action=text)
        watchers.append(await self._start_check(meeting, case, text))

        return True

    async def _case_for_action(
        self,
        meeting: MeetingState,
        stored: StoredCase,
        recent: list[Segment],
        heard: Sequence[Segment],
        action: str,
    ) -> Case:
        """Build the case Kangaroo will run for one action.

        Replay of a stored corpus case keeps that case id (and its golden label) when the
        action is the case's own candidate_action. Live detections always get a fresh custom
        case id with the recent window as the transcript.
        """
        if (
            stored.case.id != BLANK_BOARD_ID
            and normalize(action) == normalize(stored.case.content.candidate_action)
            and meeting.source_case_id == stored.case.id
        ):
            return stored.case

        update: dict[str, object] = {"segments": recent, "candidate_action": action}

        if stored.case.id == BLANK_BOARD_ID:
            people = self._people.get(meeting.id, [])
            tickets = await self.board(meeting.id)
            update["evidence"] = board_evidence(
                people, heard, tickets, action, live_calendar=self.live_calendar
            )

        content = stored.case.content.model_copy(update=update)

        async with self._case_lock:
            case = Case(id=await self.repo.next_custom_case_id(), content=content)
            await self.repo.upsert_cases([case], source="custom")

        return case

    async def _start_check(
        self, meeting: MeetingState, case: Case, action: str
    ) -> asyncio.Task[None]:
        evaluation_id = await self.runs.start(
            case.id, queue=True, user_id=meeting.user_id, source_case_id=meeting.source_case_id
        )
        self._runs.setdefault(meeting.id, []).append(evaluation_id)
        self._emit(
            meeting,
            "checking",
            case_id=case.id,
            action=action,
            evaluation_id=str(evaluation_id),
        )

        return asyncio.create_task(self._watch(meeting, evaluation_id, case, action))

    async def _watch(
        self, meeting: MeetingState, evaluation_id: uuid.UUID, case: Case, action: str
    ) -> None:
        """Wait for the run, then say whether someone needs to approve it."""
        base = {"evaluation_id": str(evaluation_id), "case_id": case.id, "action": action}

        try:
            evaluation = await self._finished(meeting, evaluation_id, base)
        except TimeoutError:
            self._emit(meeting, "run_failed", message="The check timed out.", **base)

            return
        except Exception as error:
            logger.warning(
                "meeting %s: lost track of run %s", meeting.id, evaluation_id, exc_info=True
            )
            self._emit(meeting, "run_failed", message=f"Lost track of the check: {error}", **base)

            return

        kind, data = _outcome_event(evaluation)
        self._emit(meeting, kind, **data, **base)

    async def _finished(
        self, meeting: MeetingState, evaluation_id: uuid.UUID, base: dict[str, JsonValue]
    ) -> EvaluationRecord | None:
        """Wait for the run to end, saying `started` once it leaves the queue for a slot."""
        started = False

        async with asyncio.timeout(self.run_timeout_seconds):
            while True:
                if not started and not self.runs.is_queued(evaluation_id):
                    started = True
                    self._emit(meeting, "started", **base)

                evaluation = await self.repo.get_evaluation(evaluation_id)

                if evaluation is not None and evaluation.status != "running":
                    return evaluation

                await asyncio.sleep(self.poll_seconds)


async def with_pauses(
    segments: AsyncIterator[Segment], pause_seconds: float
) -> AsyncIterator[Segment | None]:
    """The segments, with a None each time `pause_seconds` pass without a new one."""
    iterator = aiter(segments)
    pending: asyncio.Task[Segment] = asyncio.ensure_future(anext(iterator))

    try:
        while True:
            done, _ = await asyncio.wait({pending}, timeout=pause_seconds)

            if not done:
                yield None
                continue

            try:
                segment = pending.result()
            except StopAsyncIteration:
                return

            yield segment
            pending = asyncio.ensure_future(anext(iterator))
    finally:
        pending.cancel()


def _as_live(stored: StoredCase, meeting_id: str) -> StoredCase:
    """A stored case's systems, used by a live meeting held today."""
    content = stored.case.content.model_copy(update=live_fields(meeting_id))

    return stored.model_copy(update={"case": stored.case.model_copy(update={"content": content})})


def _outcome_event(evaluation: EvaluationRecord | None) -> tuple[EventKind, dict[str, JsonValue]]:
    """How a finished run shows up in the meeting: failed, waiting for approval, or settled."""
    if evaluation is None or evaluation.status != "completed":
        error = evaluation.error if evaluation and evaluation.error else "The check failed."

        return "run_failed", {"message": error}

    if evaluation.review_status == "pending":
        action = evaluation.proposed_action

        return "prompt", {
            "label": evaluation.label,
            "summary": action.summary if action else "",
            "proposers": list(evaluation.proposers),
            "voice_ok": can_use_voice(evaluation),
        }

    return "settled", {"label": evaluation.label}
