"""Runs cases through the graph in the background and records everything.

When a run finishes, its decision is saved as a precedent. Decisions that need no
reviewer (T1 notes, refusal logs) run their action at once; everything else waits
in the reviewer's queue.

Architecture
------------
    [api/routes/runs.py, live/meetings.py]                    [app.py on shutdown]
            |                                                          |
            v                                                          v
    RunService.start() --> repo.get_case(), repo.create_evaluation()   wait_all()
            |
            v
    _spawn() --(asyncio task)--> _run()   (waits for a free semaphore slot)
                                   |
                                   +--> graph.stream_run() --> [LangGraph]
                                   +--> repo.append_trace()     each TraceEvent
                                   +--> repo.fail_evaluation()  if the run crashes
                                   +--> _finish()               on the RunOutcome
                                          |
                                          +--> _save_precedent()
                                          |       +--> PrecedentIndex.embed()  (if needed)
                                          |       +--> repo.add_precedent()
                                          +--> review.execute()   (review not required)
                                          +--> matches_golden()
                                          +--> repo.complete_evaluation()

    repo = [db/repository.Repository]: Postgres in production, in-memory in tests
"""

import asyncio
import logging
import uuid

from langgraph.graph.state import CompiledStateGraph

from kangaroo.ai.agents.graph import RunOutcome, stream_run
from kangaroo.ai.precedents import PrecedentIndex
from kangaroo.db.records import StoredCase
from kangaroo.db.repository import Repository
from kangaroo.models.golden import matches_golden
from kangaroo.models.precedent import DEFAULT_USER, Precedent
from kangaroo.models.trace import TraceEvent, TraceKind
from kangaroo.policy import Policy
from kangaroo.review import execute

logger = logging.getLogger(__name__)


class CaseNotFoundError(LookupError):
    pass


class TooManyRunsError(RuntimeError):
    pass


class RunService:
    def __init__(
        self,
        repo: Repository,
        graph: CompiledStateGraph,
        policy: Policy,
        model_names: dict[str, str],
        max_concurrent: int,
        precedents: PrecedentIndex,
    ) -> None:
        self.repo = repo
        self.graph = graph
        self.policy = policy
        self.model_names = model_names
        self.max_concurrent = max_concurrent
        self.precedents = precedents
        self._slots = asyncio.Semaphore(max_concurrent)
        self._waiting_or_running = 0
        # Runs waiting for a free slot (batch and meeting runs queue).
        self._queued: set[uuid.UUID] = set()
        self._tasks: set[asyncio.Task[None]] = set()

    async def start(
        self,
        case_id: str,
        queue: bool = False,
        user_id: str = DEFAULT_USER,
        source_case_id: str | None = None,
    ) -> uuid.UUID:
        """Create an evaluation and run it in the background.

        Interactive runs are refused when every slot is busy; batch runs queue. The run
        searches `user_id`'s precedents and saves its decision as one of them. A meeting
        passes `source_case_id`, the stored case it cut this case from, so precedents
        for that case are skipped too.
        """
        if not queue and self._waiting_or_running >= self.max_concurrent:
            raise TooManyRunsError(f"{self.max_concurrent} runs are already in progress.")

        stored = await self.repo.get_case(case_id)

        if stored is None:
            raise CaseNotFoundError(case_id)

        evaluation_id = uuid.uuid4()
        await self.repo.create_evaluation(
            evaluation_id,
            case_id,
            self.model_names,
            self.policy.version,
            golden_label=stored.golden.final if stored.golden else None,
            user_id=user_id,
        )

        logger.info("run %s started for case %s (user %s)", evaluation_id, case_id, user_id)
        self._spawn(evaluation_id, stored, user_id, source_case_id)

        return evaluation_id

    def is_queued(self, evaluation_id: uuid.UUID) -> bool:
        """True while the run waits for a free slot, before any agent has started on it."""
        return evaluation_id in self._queued

    def _spawn(
        self,
        evaluation_id: uuid.UUID,
        stored: StoredCase,
        user_id: str,
        source_case_id: str | None,
    ) -> None:
        self._waiting_or_running += 1
        self._queued.add(evaluation_id)
        task = asyncio.create_task(self._run(evaluation_id, stored, user_id, source_case_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def wait_all(self) -> None:
        """Wait for every background run (used by tests and on shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks))

    async def _run(
        self,
        evaluation_id: uuid.UUID,
        stored: StoredCase,
        user_id: str,
        source_case_id: str | None,
    ) -> None:
        seq = 0
        stream = stream_run(self.graph, stored.case, user_id=user_id, source_case_id=source_case_id)

        try:
            async with self._slots:
                self._queued.discard(evaluation_id)

                async for item in stream:
                    if isinstance(item, TraceEvent):
                        seq += 1
                        await self.repo.append_trace(evaluation_id, seq, item)
                    else:
                        await self._finish(evaluation_id, stored, item, seq, user_id)
        except Exception as error:
            logger.exception("run %s crashed", evaluation_id)
            message = f"{type(error).__name__}: {error}"
            await self.repo.append_trace(
                evaluation_id,
                seq + 1,
                TraceEvent(node="runner", kind=TraceKind.ERROR, message=message),
            )
            await self.repo.fail_evaluation(evaluation_id, message)
        finally:
            self._queued.discard(evaluation_id)
            self._waiting_or_running -= 1

    async def _finish(
        self,
        evaluation_id: uuid.UUID,
        stored: StoredCase,
        outcome: RunOutcome,
        seq: int,
        user_id: str,
    ) -> None:
        decision = outcome.decision
        await self._save_precedent(evaluation_id, stored.case.id, outcome, user_id)

        # Before completing the run, so the live trace still shows it.
        if decision.review_status == "not_required":
            action = await execute(
                self.repo, evaluation_id, decision.proposed_action, authorized_by="automatic"
            )

            if action:
                message = f"Ran {action.operation} automatically (no approval needed)."
                event = TraceEvent(node="action", kind=TraceKind.ACTION, message=message)
                await self.repo.append_trace(evaluation_id, seq + 1, event)

        golden_match = matches_golden(decision, stored.golden) if stored.golden else None
        await self.repo.complete_evaluation(
            evaluation_id, decision, golden_match, outcome.proposers, outcome.precedents
        )

        logger.info(
            "run %s finished case %s: %s (%s, golden match: %s)",
            evaluation_id,
            stored.case.id,
            decision.label,
            decision.review_status,
            golden_match,
        )

    async def _save_precedent(
        self, evaluation_id: uuid.UUID, case_id: str, outcome: RunOutcome, user_id: str
    ) -> None:
        """Save the decision as one of the user's precedents. One that can't be embedded is
        skipped, not fatal."""
        decision = outcome.decision

        # The run ended before precedent search wrote a description.
        if not outcome.description:
            return

        try:
            embedding = outcome.embedding or await self.precedents.embed(outcome.description)
        except Exception:
            logger.warning(
                "couldn't embed run %s; no precedent saved", evaluation_id, exc_info=True
            )
            return

        precedent = Precedent(
            case_id=case_id,
            description=outcome.description,
            outcome=decision.label,
            rule_ids=decision.rule_ids,
            reason=decision.rationale,
            source="agent",
        )
        await self.repo.add_precedent(precedent, embedding, evaluation_id, user_id=user_id)
