"""Postgres implementation of the repository (async SQLAlchemy + psycopg).

Architecture
------------
    [app.py production_services()]   [seed.py seed()]
                     |
                     v
    make_engine(url) --(AsyncEngine)--> PostgresRepository(engine)
                                          |  satisfies db/repository.Repository
                                          v
                          async_sessionmaker --> [Postgres + pgvector]

    Writes (one transaction each):
        via _execute()   upsert_cases, upsert_golden_labels   (INSERT .. ON CONFLICT)
                         complete_evaluation --> records.decision_fields()
                         set_review_status, fail_evaluation, review_precedent,
                         delete_seed_precedents
        own session      create_evaluation, append_trace, add_precedent
                         claim_review   (UPDATE .. WHERE pending RETURNING)
                         add_review, add_action, create_fix_job   (INSERT .. RETURNING)
                         update_fix_job, fail_unfinished_fix_jobs, put_setting (upsert/delete)
    Reads:
        list_cases        --> _latest_label_subquery()   (label of newest completed run)
        search_precedents --> _visible_to() + cosine_distance --> _precedent()
        list_precedents   --> _visible_to() (only if user_id given) --> _precedent()
        list_trace        --> _trace_record()
        get_case, next_custom_case_id, get/list_evaluation(s), list_reviews, list_actions,
        get_action, get_fix_job, latest_fix_job, get_setting

    db/tables.py *Row --(model_validate / _precedent / _trace_record)--> db/records.py
    and kangaroo.models objects, so no ORM object leaves this module.
"""

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import ColumnElement, Executable, ScalarSelect, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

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
from kangaroo.db.tables import (
    AppSettingRow,
    CaseRow,
    EvaluationRow,
    FixJobRow,
    GoldenLabelRow,
    GoogleConnectionRow,
    PrecedentRow,
    ReviewerDecisionRow,
    SimulatedActionRow,
    TraceEventRow,
)
from kangaroo.models.case import Case
from kangaroo.models.decision import Decision, ReviewStatus
from kangaroo.models.golden import GoldenLabel
from kangaroo.models.precedent import DEFAULT_USER, Precedent, PrecedentSource
from kangaroo.models.trace import TraceEvent

# The single Google connection row: the meeting host's account.
HOST_CONNECTION = "host"


def make_engine(url: str) -> AsyncEngine:
    # Neon closes idle connections; pre-ping avoids handing out dead ones.
    return create_async_engine(url, pool_pre_ping=True)


class PostgresRepository:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine
        self._session = async_sessionmaker(engine, expire_on_commit=False)

    async def _execute(self, statement: Executable) -> None:
        async with self._session.begin() as session:
            await session.execute(statement)

    async def upsert_cases(self, cases: list[Case], source: CaseSource) -> None:
        if not cases:
            return

        rows = [
            {"id": case.id, "content": case.content.model_dump(mode="json"), "source": source}
            for case in cases
        ]
        statement = insert(CaseRow).values(rows)
        statement = statement.on_conflict_do_update(
            index_elements=[CaseRow.id],
            set_={"content": statement.excluded.content, "source": statement.excluded.source},
        )
        await self._execute(statement)

    async def upsert_golden_labels(self, labels: list[GoldenLabel]) -> None:
        if not labels:
            return

        statement = insert(GoldenLabelRow).values([label.model_dump() for label in labels])
        statement = statement.on_conflict_do_update(
            index_elements=[GoldenLabelRow.case_id],
            set_={
                "final": statement.excluded.final,
                "notes": statement.excluded.notes,
                "action_tier": statement.excluded.action_tier,
            },
        )
        await self._execute(statement)

    async def list_cases(self) -> list[CaseSummary]:
        query = (
            select(CaseRow, GoldenLabelRow.final, _latest_label_subquery())
            .outerjoin(GoldenLabelRow, GoldenLabelRow.case_id == CaseRow.id)
            .order_by(CaseRow.id)
        )

        async with self._session() as session:
            rows = (await session.execute(query)).all()

        return [
            CaseSummary(
                id=row.id,
                source=row.source,
                meeting_type=row.content["meeting_type"],
                meeting_date=row.content["meeting_date"],
                candidate_action=row.content["candidate_action"],
                golden_label=golden,
                last_label=last_label,
            )
            for row, golden, last_label in rows
        ]

    async def get_case(self, case_id: str) -> StoredCase | None:
        query = (
            select(CaseRow, GoldenLabelRow)
            .outerjoin(GoldenLabelRow, GoldenLabelRow.case_id == CaseRow.id)
            .where(CaseRow.id == case_id)
        )

        async with self._session() as session:
            found = (await session.execute(query)).first()

        if found is None:
            return None

        row, golden = found

        return StoredCase(
            case=Case.model_validate({"id": row.id, "content": row.content}),
            source=row.source,
            golden=GoldenLabel.model_validate(golden, from_attributes=True) if golden else None,
        )

    async def next_custom_case_id(self) -> str:
        query = select(func.count()).select_from(CaseRow).where(CaseRow.source == "custom")

        async with self._session() as session:
            count = await session.scalar(query)

        return f"C-{(count or 0) + 1:03d}"

    async def create_evaluation(
        self,
        evaluation_id: uuid.UUID,
        case_id: str,
        models: dict[str, str],
        policy_version: str,
        golden_label: str | None,
        user_id: str = DEFAULT_USER,
    ) -> None:
        async with self._session.begin() as session:
            session.add(
                EvaluationRow(
                    id=evaluation_id,
                    case_id=case_id,
                    user_id=user_id,
                    status="running",
                    models=models,
                    policy_version=policy_version,
                    golden_label=golden_label,
                )
            )

    async def complete_evaluation(
        self,
        evaluation_id: uuid.UUID,
        decision: Decision,
        golden_match: bool | None,
        proposers: list[str],
        precedents: list[Precedent],
    ) -> None:
        statement = (
            update(EvaluationRow)
            .where(EvaluationRow.id == evaluation_id)
            .values(
                **decision_fields(decision, golden_match, proposers, precedents),
                finished_at=func.now(),
            )
        )
        await self._execute(statement)

    async def claim_review(self, evaluation_id: uuid.UUID, status: ReviewStatus) -> bool:
        statement = (
            update(EvaluationRow)
            .where(EvaluationRow.id == evaluation_id, EvaluationRow.review_status == "pending")
            .values(review_status=status)
            .returning(EvaluationRow.id)
        )

        async with self._session.begin() as session:
            claimed = (await session.execute(statement)).first()

        return claimed is not None

    async def set_review_status(self, evaluation_id: uuid.UUID, status: ReviewStatus) -> None:
        statement = (
            update(EvaluationRow)
            .where(EvaluationRow.id == evaluation_id)
            .values(review_status=status)
        )
        await self._execute(statement)

    async def fail_evaluation(self, evaluation_id: uuid.UUID, error: str) -> None:
        statement = (
            update(EvaluationRow)
            .where(EvaluationRow.id == evaluation_id)
            .values(status="failed", error=error, finished_at=func.now())
        )
        await self._execute(statement)

    async def get_evaluation(self, evaluation_id: uuid.UUID) -> EvaluationRecord | None:
        async with self._session() as session:
            row = await session.get(EvaluationRow, evaluation_id)

        return EvaluationRecord.model_validate(row, from_attributes=True) if row else None

    async def list_evaluations(
        self,
        case_id: str | None = None,
        limit: int = 100,
        review_status: ReviewStatus | None = None,
    ) -> list[EvaluationRecord]:
        query = select(EvaluationRow).order_by(EvaluationRow.created_at.desc()).limit(limit)

        if case_id is not None:
            query = query.where(EvaluationRow.case_id == case_id)

        if review_status is not None:
            query = query.where(EvaluationRow.review_status == review_status)

        async with self._session() as session:
            rows = (await session.scalars(query)).all()

        return [EvaluationRecord.model_validate(row, from_attributes=True) for row in rows]

    async def append_trace(self, evaluation_id: uuid.UUID, seq: int, event: TraceEvent) -> None:
        async with self._session.begin() as session:
            session.add(
                TraceEventRow(
                    evaluation_id=evaluation_id,
                    seq=seq,
                    node=event.node,
                    kind=event.kind.value,
                    message=event.message,
                    payload=event.payload,
                    at=event.at,
                )
            )

    async def list_trace(self, evaluation_id: uuid.UUID, after_seq: int = 0) -> list[TraceRecord]:
        query = (
            select(TraceEventRow)
            .where(TraceEventRow.evaluation_id == evaluation_id, TraceEventRow.seq > after_seq)
            .order_by(TraceEventRow.seq)
        )

        async with self._session() as session:
            rows = (await session.scalars(query)).all()

        return [_trace_record(row) for row in rows]

    async def add_review(
        self,
        evaluation_id: uuid.UUID,
        decision: ReviewChoice,
        reviewer: str,
        note: str,
        outcome: str | None = None,
    ) -> ReviewRecord:
        statement = (
            insert(ReviewerDecisionRow)
            .values(
                evaluation_id=evaluation_id,
                decision=decision,
                reviewer=reviewer,
                note=note,
                outcome=outcome,
            )
            .returning(ReviewerDecisionRow)
        )

        async with self._session.begin() as session:
            row = (await session.scalars(statement)).one()

        return ReviewRecord.model_validate(row, from_attributes=True)

    async def list_reviews(self, evaluation_id: uuid.UUID) -> list[ReviewRecord]:
        query = (
            select(ReviewerDecisionRow)
            .where(ReviewerDecisionRow.evaluation_id == evaluation_id)
            .order_by(ReviewerDecisionRow.created_at)
        )

        async with self._session() as session:
            rows = (await session.scalars(query)).all()

        return [ReviewRecord.model_validate(row, from_attributes=True) for row in rows]

    async def add_precedent(
        self,
        precedent: Precedent,
        embedding: list[float],
        evaluation_id: uuid.UUID | None = None,
        user_id: str | None = None,
    ) -> None:
        values = precedent.model_dump(exclude={"similarity"})
        row = PrecedentRow(
            **values, embedding=embedding, evaluation_id=evaluation_id, user_id=user_id
        )

        async with self._session.begin() as session:
            session.add(row)

    async def search_precedents(
        self,
        embedding: list[float],
        limit: int,
        *,
        user_id: str,
        exclude_case_ids: Sequence[str] = (),
    ) -> list[Precedent]:
        distance = PrecedentRow.embedding.cosine_distance(embedding)
        query = select(PrecedentRow, distance).where(_visible_to(user_id))

        if exclude_case_ids:
            query = query.where(PrecedentRow.case_id.not_in(list(exclude_case_ids)))

        query = query.order_by(distance).limit(limit)

        async with self._session() as session:
            rows = (await session.execute(query)).all()

        return [_precedent(row, similarity=1 - float(d)) for row, d in rows]

    async def review_precedent(
        self,
        evaluation_id: uuid.UUID,
        source: PrecedentSource,
        outcome: str,
        rule_ids: list[str],
        reason: str,
    ) -> None:
        statement = (
            update(PrecedentRow)
            .where(PrecedentRow.evaluation_id == evaluation_id)
            .values(
                source=source,
                outcome=outcome,
                rule_ids=rule_ids,
                reason=reason,
                updated_at=func.now(),
            )
        )
        await self._execute(statement)

    async def delete_seed_precedents(self) -> None:
        await self._execute(delete(PrecedentRow).where(PrecedentRow.source == "seed"))

    async def list_precedents(
        self, limit: int = 200, user_id: str | None = None
    ) -> list[Precedent]:
        query = select(PrecedentRow)

        if user_id is not None:
            query = query.where(_visible_to(user_id))

        query = query.order_by(PrecedentRow.updated_at.desc()).limit(limit)

        async with self._session() as session:
            rows = (await session.scalars(query)).all()

        return [_precedent(row) for row in rows]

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
        statement = (
            insert(SimulatedActionRow)
            .values(
                evaluation_id=evaluation_id,
                operation=operation,
                title=title,
                body=body,
                authorized_by=authorized_by,
                external_id=external_id,
                external_url=external_url,
            )
            .returning(SimulatedActionRow)
        )

        async with self._session.begin() as session:
            row = (await session.scalars(statement)).one()

        return ActionRecord.model_validate(row, from_attributes=True)

    async def list_actions(self, evaluation_id: uuid.UUID) -> list[ActionRecord]:
        query = (
            select(SimulatedActionRow)
            .where(SimulatedActionRow.evaluation_id == evaluation_id)
            .order_by(SimulatedActionRow.id)
        )

        async with self._session() as session:
            rows = (await session.scalars(query)).all()

        return [ActionRecord.model_validate(row, from_attributes=True) for row in rows]

    async def get_google_connection(self) -> GoogleConnection | None:
        async with self._session() as session:
            row = await session.get(GoogleConnectionRow, HOST_CONNECTION)

        return GoogleConnection.model_validate(row, from_attributes=True) if row else None

    async def save_google_connection(self, connection: GoogleConnection) -> None:
        values = connection.model_dump(exclude={"connected_at"})
        statement = (
            insert(GoogleConnectionRow)
            .values(id=HOST_CONNECTION, **values)
            .on_conflict_do_update(
                index_elements=[GoogleConnectionRow.id], set_={**values, "connected_at": func.now()}
            )
        )

        async with self._session.begin() as session:
            await session.execute(statement)

    async def delete_google_connection(self) -> None:
        async with self._session.begin() as session:
            await session.execute(
                delete(GoogleConnectionRow).where(GoogleConnectionRow.id == HOST_CONNECTION)
            )

    async def get_action(self, action_id: int) -> ActionRecord | None:
        async with self._session() as session:
            row = await session.get(SimulatedActionRow, action_id)

        return ActionRecord.model_validate(row, from_attributes=True) if row else None

    async def create_fix_job(self, action_id: int, repo: str, message: str) -> FixJobRecord:
        statement = (
            insert(FixJobRow)
            .values(action_id=action_id, status="queued", message=message, repo=repo)
            .returning(FixJobRow)
        )

        async with self._session.begin() as session:
            row = (await session.scalars(statement)).one()

        return FixJobRecord.model_validate(row, from_attributes=True)

    async def update_fix_job(self, job_id: int, changes: FixJobChanges) -> None:
        await self._execute(
            update(FixJobRow)
            .where(FixJobRow.id == job_id)
            .values(**changes.fields(), updated_at=func.now())
        )

    async def get_fix_job(self, job_id: int) -> FixJobRecord | None:
        async with self._session() as session:
            row = await session.get(FixJobRow, job_id)

        return FixJobRecord.model_validate(row, from_attributes=True) if row else None

    async def latest_fix_job(self, action_id: int) -> FixJobRecord | None:
        query = (
            select(FixJobRow)
            .where(FixJobRow.action_id == action_id)
            .order_by(FixJobRow.id.desc())
            .limit(1)
        )

        async with self._session() as session:
            row = await session.scalar(query)

        return FixJobRecord.model_validate(row, from_attributes=True) if row else None

    async def fail_unfinished_fix_jobs(self, message: str) -> int:
        statement = (
            update(FixJobRow)
            .where(FixJobRow.status.not_in(FINAL_FIX_STATUSES))
            .values(status="failed", message=message, updated_at=func.now())
            .returning(FixJobRow.id)
        )

        async with self._session.begin() as session:
            return len((await session.scalars(statement)).all())

    async def get_setting(self, key: str) -> dict[str, Any] | None:
        async with self._session() as session:
            row = await session.get(AppSettingRow, key)

        return dict(row.value) if row else None

    async def put_setting(self, key: str, value: dict[str, Any] | None, updated_by: str) -> None:
        if value is None:
            await self._execute(delete(AppSettingRow).where(AppSettingRow.key == key))
            return

        statement = insert(AppSettingRow).values(key=key, value=value, updated_by=updated_by)
        await self._execute(
            statement.on_conflict_do_update(
                index_elements=[AppSettingRow.key],
                set_={"value": value, "updated_by": updated_by, "updated_at": func.now()},
            )
        )

    async def close(self) -> None:
        await self.engine.dispose()


def _latest_label_subquery() -> ScalarSelect[str | None]:
    """The label of each case's newest completed run, correlated to the outer CaseRow."""
    return (
        select(EvaluationRow.label)
        .where(EvaluationRow.case_id == CaseRow.id, EvaluationRow.status == "completed")
        .order_by(EvaluationRow.created_at.desc())
        .limit(1)
        .correlate(CaseRow)
        .scalar_subquery()
    )


def _visible_to(user_id: str) -> ColumnElement[bool]:
    """The user's own precedents and the shared (seed) ones."""
    return or_(PrecedentRow.user_id == user_id, PrecedentRow.user_id.is_(None))


def _trace_record(row: TraceEventRow) -> TraceRecord:
    event = TraceEvent(
        node=row.node, kind=row.kind, message=row.message, payload=row.payload, at=row.at
    )

    return TraceRecord(seq=row.seq, event=event)


def _precedent(row: PrecedentRow, similarity: float | None = None) -> Precedent:
    return Precedent(
        case_id=row.case_id,
        description=row.description,
        outcome=row.outcome,
        rule_ids=row.rule_ids,
        reason=row.reason,
        source=row.source,
        similarity=similarity,
    )
