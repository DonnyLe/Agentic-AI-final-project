"""The storage interface the rest of the app depends on.

`PostgresRepository` (kangaroo.db.postgres) is the real implementation.
`InMemoryRepository` (kangaroo.db.memory) is a fake for tests.

Architecture
------------
    [api/services.py]   [ai/agents/runner.py]   [review.py]
    [live/meetings.py]  [live/approvers.py]     [ai/tools/actions.py]
                              |  (type against the Protocol only)
                              v
                   Repository (Protocol, this file)
                              ^
                              |  satisfied structurally (no subclassing)
             +----------------+-----------------+
             |                                  |
    PostgresRepository (db/postgres.py)   InMemoryRepository (db/memory.py)
      built by [app.py], [seed.py]          built by [evaluation/run.py],
             |                              [evaluation/learning.py], [tests]
             v                                  |
    [Postgres + pgvector]                       v
                                          Python dicts and lists

    Method groups (all async; results are db/records.py or kangaroo.models objects):
        cases        upsert_cases, upsert_golden_labels, list_cases, get_case,
                     next_custom_case_id
        evaluations  create_/complete_/fail_/get_evaluation, list_evaluations,
                     set_review_status, claim_review (atomic "pending" -> status)
        trace        append_trace, list_trace
        reviews      add_review, list_reviews
        precedents   add_/search_/review_/list_precedent(s), delete_seed_precedents
        actions      add_action, list_actions, get_action
        fix jobs     create_fix_job, update_fix_job, get_fix_job, latest_fix_job,
                     fail_unfinished_fix_jobs
        settings     get_setting, put_setting
        lifecycle    close
"""

import uuid
from collections.abc import Sequence
from typing import Any, Protocol

from kangaroo.db.records import (
    ActionRecord,
    CaseSource,
    CaseSummary,
    EvaluationRecord,
    FixJobChanges,
    FixJobRecord,
    GoogleConnection,
    ReviewChoice,
    ReviewRecord,
    StoredCase,
    TraceRecord,
)
from kangaroo.models.case import Case
from kangaroo.models.decision import Decision, ReviewStatus
from kangaroo.models.golden import GoldenLabel
from kangaroo.models.precedent import DEFAULT_USER, Precedent, PrecedentSource
from kangaroo.models.trace import TraceEvent


class Repository(Protocol):
    async def upsert_cases(self, cases: list[Case], source: CaseSource) -> None: ...

    async def upsert_golden_labels(self, labels: list[GoldenLabel]) -> None: ...

    async def list_cases(self) -> list[CaseSummary]: ...

    async def get_case(self, case_id: str) -> StoredCase | None: ...

    async def next_custom_case_id(self) -> str: ...

    async def create_evaluation(
        self,
        evaluation_id: uuid.UUID,
        case_id: str,
        models: dict[str, str],
        policy_version: str,
        golden_label: str | None,
        user_id: str = DEFAULT_USER,
    ) -> None: ...

    async def complete_evaluation(
        self,
        evaluation_id: uuid.UUID,
        decision: Decision,
        golden_match: bool | None,
        proposers: list[str],
        precedents: list[Precedent],
    ) -> None:
        """Store the decision; its review_status puts the run in the queue or closes it."""
        ...

    async def set_review_status(self, evaluation_id: uuid.UUID, status: ReviewStatus) -> None: ...

    async def claim_review(self, evaluation_id: uuid.UUID, status: ReviewStatus) -> bool:
        """Move a pending run to `status` in one step. False if it was no longer pending,
        so two reviews sent at once can't both run the action."""
        ...

    async def fail_evaluation(self, evaluation_id: uuid.UUID, error: str) -> None: ...

    async def get_evaluation(self, evaluation_id: uuid.UUID) -> EvaluationRecord | None: ...

    async def list_evaluations(
        self,
        case_id: str | None = None,
        limit: int = 100,
        review_status: ReviewStatus | None = None,
    ) -> list[EvaluationRecord]: ...

    async def append_trace(self, evaluation_id: uuid.UUID, seq: int, event: TraceEvent) -> None: ...

    async def list_trace(
        self, evaluation_id: uuid.UUID, after_seq: int = 0
    ) -> list[TraceRecord]: ...

    async def add_review(
        self,
        evaluation_id: uuid.UUID,
        decision: ReviewChoice,
        reviewer: str,
        note: str,
        outcome: str | None = None,
    ) -> ReviewRecord: ...

    async def list_reviews(self, evaluation_id: uuid.UUID) -> list[ReviewRecord]: ...

    async def add_precedent(
        self,
        precedent: Precedent,
        embedding: list[float],
        evaluation_id: uuid.UUID | None = None,
        user_id: str | None = None,
    ) -> None:
        """Save a precedent for `user_id`, or for everyone when it's None (seed precedents)."""
        ...

    async def search_precedents(
        self,
        embedding: list[float],
        limit: int,
        *,
        user_id: str,
        exclude_case_ids: Sequence[str] = (),
    ) -> list[Precedent]:
        """The nearest precedents among `user_id`'s and the shared ones, skipping any
        for the excluded cases."""
        ...

    async def review_precedent(
        self,
        evaluation_id: uuid.UUID,
        source: PrecedentSource,
        outcome: str,
        rule_ids: list[str],
        reason: str,
    ) -> None:
        """Record a reviewer's verdict on the precedent saved for a run (if one was saved)."""
        ...

    async def delete_seed_precedents(self) -> None: ...

    async def list_precedents(
        self, limit: int = 200, user_id: str | None = None
    ) -> list[Precedent]:
        """Newest first; with `user_id`, only that user's and the shared ones."""
        ...

    async def add_action(
        self,
        evaluation_id: uuid.UUID,
        operation: str,
        title: str,
        body: str,
        authorized_by: str,
        external_id: str = "",
        external_url: str = "",
    ) -> ActionRecord: ...

    async def list_actions(self, evaluation_id: uuid.UUID) -> list[ActionRecord]: ...

    async def get_google_connection(self) -> GoogleConnection | None: ...

    async def save_google_connection(self, connection: GoogleConnection) -> None: ...

    async def delete_google_connection(self) -> None: ...
    async def get_action(self, action_id: int) -> ActionRecord | None: ...

    async def create_fix_job(self, action_id: int, repo: str, message: str) -> FixJobRecord:
        """A new job for the ticket, queued."""
        ...

    async def update_fix_job(self, job_id: int, changes: FixJobChanges) -> None: ...

    async def get_fix_job(self, job_id: int) -> FixJobRecord | None: ...

    async def latest_fix_job(self, action_id: int) -> FixJobRecord | None:
        """The ticket's newest job: the one its status shows."""
        ...

    async def fail_unfinished_fix_jobs(self, message: str) -> int:
        """Mark every job that isn't finished as failed (after a restart); how many."""
        ...

    async def get_setting(self, key: str) -> dict[str, Any] | None: ...

    async def put_setting(self, key: str, value: dict[str, Any] | None, updated_by: str) -> None:
        """Save a setting, or delete it when `value` is None."""
        ...

    async def close(self) -> None: ...
