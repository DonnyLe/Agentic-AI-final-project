"""In-memory repository with PostgresRepository's interface: a fake for tests, and the eval's
isolated precedent store.

Architecture
------------
    [tests/conftest.py, tests/fakes.py]   [evaluation/run.py seeded_store()]
                    |                     [evaluation/learning.py condition_store()]
                    |                                  |
                    +----------------+-----------------+
                                     v
    InMemoryRepository()   satisfies db/repository.Repository, and ai/precedents.PrecedentStore
          |                (the eval hands it to PrecedentIndex)
          |
          +--> self.cases / golden / evaluations / trace / reviews / actions  (dicts, lists)
          |       complete_evaluation --> records.decision_fields()
          |       claim_review --> set_review_status()   (only while still "pending")
          |       list_cases --> _latest_label()          (label of newest completed run)
          |
          +--> self.fix_jobs / settings      (fix jobs, shared settings)
          |
          +--> self.precedents: list[StoredPrecedent]
                  search_precedents --> StoredPrecedent.visible_to() + _cosine() --> top N
                  list_precedents   --> StoredPrecedent.visible_to()   (newest first)
                  review_precedent / delete_seed_precedents rewrite matching entries
"""

import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from kangaroo.db.records import (
    FINAL_FIX_STATUSES,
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
    decision_fields,
)
from kangaroo.models.case import Case
from kangaroo.models.decision import Decision, ReviewStatus
from kangaroo.models.golden import GoldenLabel
from kangaroo.models.precedent import DEFAULT_USER, Precedent, PrecedentSource
from kangaroo.models.trace import TraceEvent


@dataclass
class StoredPrecedent:
    precedent: Precedent
    embedding: list[float]
    evaluation_id: uuid.UUID | None
    # None for shared (seed) precedents.
    user_id: str | None

    def visible_to(self, user_id: str) -> bool:
        return self.user_id in (user_id, None)


class InMemoryRepository:
    def __init__(self) -> None:
        self.cases: dict[str, tuple[Case, CaseSource]] = {}
        self.golden: dict[str, GoldenLabel] = {}
        self.evaluations: dict[uuid.UUID, EvaluationRecord] = {}
        self.trace: dict[uuid.UUID, list[TraceRecord]] = {}
        self.reviews: list[ReviewRecord] = []
        self.precedents: list[StoredPrecedent] = []
        self.actions: list[ActionRecord] = []
        self.google: GoogleConnection | None = None
        self.fix_jobs: list[FixJobRecord] = []
        self.settings: dict[str, dict[str, Any]] = {}

    async def upsert_cases(self, cases: list[Case], source: CaseSource) -> None:
        for case in cases:
            self.cases[case.id] = (case, source)

    async def upsert_golden_labels(self, labels: list[GoldenLabel]) -> None:
        self.golden.update({label.case_id: label for label in labels})

    async def list_cases(self) -> list[CaseSummary]:
        return [
            CaseSummary(
                id=case_id,
                source=source,
                meeting_type=case.content.meeting_type,
                meeting_date=case.content.meeting_date.isoformat()
                if case.content.meeting_date
                else None,
                candidate_action=case.content.candidate_action,
                golden_label=self.golden[case_id].final if case_id in self.golden else None,
                last_label=self._latest_label(case_id),
            )
            for case_id, (case, source) in sorted(self.cases.items())
        ]

    async def get_case(self, case_id: str) -> StoredCase | None:
        if case_id not in self.cases:
            return None

        case, source = self.cases[case_id]

        return StoredCase(case=case, source=source, golden=self.golden.get(case_id))

    async def next_custom_case_id(self) -> str:
        count = sum(1 for _, source in self.cases.values() if source == "custom")

        return f"C-{count + 1:03d}"

    async def create_evaluation(
        self,
        evaluation_id: uuid.UUID,
        case_id: str,
        models: dict[str, str],
        policy_version: str,
        golden_label: str | None,
        user_id: str = DEFAULT_USER,
    ) -> None:
        self.evaluations[evaluation_id] = EvaluationRecord(
            id=evaluation_id,
            case_id=case_id,
            user_id=user_id,
            status="running",
            rationale="",
            models=dict(models),
            policy_version=policy_version,
            golden_label=golden_label,
            review_status="not_required",
            created_at=datetime.now(UTC),
        )

    async def complete_evaluation(
        self,
        evaluation_id: uuid.UUID,
        decision: Decision,
        golden_match: bool | None,
        proposers: list[str],
        precedents: list[Precedent],
    ) -> None:
        fields = decision_fields(decision, golden_match, proposers, precedents)
        self.evaluations[evaluation_id] = EvaluationRecord.model_validate(
            {
                **self.evaluations[evaluation_id].model_dump(),
                **fields,
                "finished_at": datetime.now(UTC),
            }
        )

    async def claim_review(self, evaluation_id: uuid.UUID, status: ReviewStatus) -> bool:
        if self.evaluations[evaluation_id].review_status != "pending":
            return False

        await self.set_review_status(evaluation_id, status)

        return True

    async def set_review_status(self, evaluation_id: uuid.UUID, status: ReviewStatus) -> None:
        self.evaluations[evaluation_id] = self.evaluations[evaluation_id].model_copy(
            update={"review_status": status}
        )

    async def fail_evaluation(self, evaluation_id: uuid.UUID, error: str) -> None:
        self.evaluations[evaluation_id] = self.evaluations[evaluation_id].model_copy(
            update={"status": "failed", "error": error, "finished_at": datetime.now(UTC)}
        )

    async def get_evaluation(self, evaluation_id: uuid.UUID) -> EvaluationRecord | None:
        return self.evaluations.get(evaluation_id)

    async def list_evaluations(
        self,
        case_id: str | None = None,
        limit: int = 100,
        review_status: ReviewStatus | None = None,
    ) -> list[EvaluationRecord]:
        records = sorted(self.evaluations.values(), key=lambda r: r.created_at, reverse=True)
        records = [r for r in records if case_id is None or r.case_id == case_id]

        return [r for r in records if review_status in (None, r.review_status)][:limit]

    async def append_trace(self, evaluation_id: uuid.UUID, seq: int, event: TraceEvent) -> None:
        self.trace.setdefault(evaluation_id, []).append(TraceRecord(seq=seq, event=event))

    async def list_trace(self, evaluation_id: uuid.UUID, after_seq: int = 0) -> list[TraceRecord]:
        return [r for r in self.trace.get(evaluation_id, []) if r.seq > after_seq]

    async def add_review(
        self,
        evaluation_id: uuid.UUID,
        decision: ReviewChoice,
        reviewer: str,
        note: str,
        outcome: str | None = None,
    ) -> ReviewRecord:
        record = ReviewRecord(
            id=len(self.reviews) + 1,
            evaluation_id=evaluation_id,
            decision=decision,
            reviewer=reviewer,
            note=note,
            outcome=outcome,
            created_at=datetime.now(UTC),
        )
        self.reviews.append(record)

        return record

    async def list_reviews(self, evaluation_id: uuid.UUID) -> list[ReviewRecord]:
        return [r for r in self.reviews if r.evaluation_id == evaluation_id]

    async def add_precedent(
        self,
        precedent: Precedent,
        embedding: list[float],
        evaluation_id: uuid.UUID | None = None,
        user_id: str | None = None,
    ) -> None:
        self.precedents.append(StoredPrecedent(precedent, embedding, evaluation_id, user_id))

    async def search_precedents(
        self,
        embedding: list[float],
        limit: int,
        *,
        user_id: str,
        exclude_case_ids: Sequence[str] = (),
    ) -> list[Precedent]:
        scored = [
            s.precedent.model_copy(update={"similarity": _cosine(embedding, s.embedding)})
            for s in self.precedents
            if s.visible_to(user_id) and s.precedent.case_id not in exclude_case_ids
        ]

        return sorted(scored, key=lambda p: p.similarity or 0.0, reverse=True)[:limit]

    async def review_precedent(
        self,
        evaluation_id: uuid.UUID,
        source: PrecedentSource,
        outcome: str,
        rule_ids: list[str],
        reason: str,
    ) -> None:
        update = {"source": source, "outcome": outcome, "rule_ids": rule_ids, "reason": reason}

        for stored in self.precedents:
            if stored.evaluation_id == evaluation_id:
                stored.precedent = stored.precedent.model_copy(update=update)

    async def delete_seed_precedents(self) -> None:
        self.precedents = [s for s in self.precedents if s.precedent.source != "seed"]

    async def list_precedents(
        self, limit: int = 200, user_id: str | None = None
    ) -> list[Precedent]:
        return [
            s.precedent
            for s in reversed(self.precedents)
            if user_id is None or s.visible_to(user_id)
        ][:limit]

    async def add_action(
        self,
        evaluation_id: uuid.UUID,
        operation: str,
        title: str,
        body: str,
        authorized_by: str,
        external_id: str = "",
        external_url: str = "",
    ) -> ActionRecord:
        record = ActionRecord(
            external_id=external_id,
            external_url=external_url,
            id=len(self.actions) + 1,
            evaluation_id=evaluation_id,
            operation=operation,
            title=title,
            body=body,
            authorized_by=authorized_by,
            created_at=datetime.now(UTC),
        )
        self.actions.append(record)

        return record

    async def list_actions(self, evaluation_id: uuid.UUID) -> list[ActionRecord]:
        return [a for a in self.actions if a.evaluation_id == evaluation_id]

    async def get_google_connection(self) -> GoogleConnection | None:
        return self.google

    async def save_google_connection(self, connection: GoogleConnection) -> None:
        self.google = connection

    async def delete_google_connection(self) -> None:
        self.google = None

    async def get_action(self, action_id: int) -> ActionRecord | None:
        return next((a for a in self.actions if a.id == action_id), None)

    async def create_fix_job(self, action_id: int, repo: str, message: str) -> FixJobRecord:
        now = datetime.now(UTC)
        job = FixJobRecord(
            id=len(self.fix_jobs) + 1,
            action_id=action_id,
            status="queued",
            message=message,
            repo=repo,
            goal="",
            branch=None,
            pr_url=None,
            pr_number=None,
            test_command=None,
            test_exit_code=None,
            test_output=None,
            created_at=now,
            updated_at=now,
        )
        self.fix_jobs.append(job)

        return job

    async def update_fix_job(self, job_id: int, changes: FixJobChanges) -> None:
        index = next(i for i, job in enumerate(self.fix_jobs) if job.id == job_id)
        self.fix_jobs[index] = self.fix_jobs[index].model_copy(
            update={**changes.fields(), "updated_at": datetime.now(UTC)}
        )

    async def get_fix_job(self, job_id: int) -> FixJobRecord | None:
        return next((job for job in self.fix_jobs if job.id == job_id), None)

    async def latest_fix_job(self, action_id: int) -> FixJobRecord | None:
        return next((job for job in reversed(self.fix_jobs) if job.action_id == action_id), None)

    async def fail_unfinished_fix_jobs(self, message: str) -> int:
        unfinished = [job.id for job in self.fix_jobs if job.status not in FINAL_FIX_STATUSES]

        for job_id in unfinished:
            await self.update_fix_job(job_id, FixJobChanges(status="failed", message=message))

        return len(unfinished)

    async def get_setting(self, key: str) -> dict[str, Any] | None:
        return self.settings.get(key)

    async def put_setting(self, key: str, value: dict[str, Any] | None, updated_by: str) -> None:
        if value is None:
            self.settings.pop(key, None)
        else:
            self.settings[key] = value

    async def close(self) -> None:
        return None

    def _latest_label(self, case_id: str) -> str | None:
        completed = [
            r for r in self.evaluations.values() if r.case_id == case_id and r.status == "completed"
        ]

        return max(completed, key=lambda r: r.created_at).label if completed else None


def _cosine(a: list[float], b: list[float]) -> float:
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))

    return sum(x * y for x, y in zip(a, b, strict=True)) / norm if norm else 0.0
