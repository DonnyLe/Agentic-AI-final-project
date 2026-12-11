"""Runs cases through the graph in the background and records everything.

When a run finishes, its decision is saved as a precedent. Decisions that need no
reviewer (T1 notes, refusal logs) run their action at once; everything else waits
in the reviewer's queue.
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
from kangaroo.models.precedent import Precedent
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
        self._tasks: set[asyncio.Task[None]] = set()

    async def start(self, case_id: str, queue: bool = False) -> uuid.UUID:
        """Create an evaluation and run it in the background.

        Interactive runs are refused when every slot is busy; batch runs queue.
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
        )

        logger.info("run %s started for case %s", evaluation_id, case_id)
        self._waiting_or_running += 1
        task = asyncio.create_task(self._run(evaluation_id, stored))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

        return evaluation_id

    async def wait_all(self) -> None:
        """Wait for every background run (used by tests and on shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks))

    async def _run(self, evaluation_id: uuid.UUID, stored: StoredCase) -> None:
        seq = 0

        try:
            async with self._slots:
                async for item in stream_run(self.graph, stored.case):
                    if isinstance(item, TraceEvent):
                        seq += 1
                        await self.repo.append_trace(evaluation_id, seq, item)
                    else:
                        await self._finish(evaluation_id, stored, item, seq)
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
            self._waiting_or_running -= 1

    async def _finish(
        self, evaluation_id: uuid.UUID, stored: StoredCase, outcome: RunOutcome, seq: int
    ) -> None:
        decision = outcome.decision
        await self._save_precedent(evaluation_id, stored.case.id, outcome)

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
        self, evaluation_id: uuid.UUID, case_id: str, outcome: RunOutcome
    ) -> None:
        """Every decision becomes a precedent. Without an embedding it can't be searched,
        so it's skipped with a warning rather than failing the run."""
        decision = outcome.decision

        if not outcome.description:
            return  # the run ended before precedent search, so there's nothing to describe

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
        await self.repo.add_precedent(precedent, embedding, evaluation_id)
