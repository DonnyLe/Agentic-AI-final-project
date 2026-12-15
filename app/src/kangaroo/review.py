"""Reviewer decisions: approving runs the proposed action; rejecting records a correction.

Both outcomes update the precedent saved for the run, so later similar cases see
the reviewer's decision.

Architecture
------------
    [api/routes/runs.py] -----> ReviewService.approve() / .reject()
    [api/routes/meetings.py] -> ReviewService.decide()
                                  +--> approve()   decision == "approve"
                                  +--> decline()   reject with no outcome (spoken)
                                  +--> reject()    reject with an outcome
    [ai/agents/runner.py] ----> execute()          actions that need no reviewer

    approve(): _pending() --> same_person() [ai/agents/guards.py] --> _claim("approved")
                 --> execute() --> repo.add_review() --> repo.review_precedent("approved")
                 (execute() raises: repo.set_review_status("pending"), re-raise)
    reject():  _pending() --> outcome_problems() --> _claim("rejected")
                 --> repo.add_review(label) --> repo.review_precedent("corrected")
    decline(): _pending() --> _claim("rejected") --> repo.add_review()   (no precedent)

    execute() --> build_action_tool().ainvoke() [ai/tools/actions.py] --> repo.add_action()
                  (no action or HOLD_FOR_REVIEW: runs nothing)
    _pending() --> repo.get_evaluation()        _claim() --> repo.claim_review()
    outcome_problems() --> normalize_label() [models/golden.py], checked against Policy
    repo = [db/repository.py] Repository (Postgres in production)
"""

import json
import uuid

from kangaroo.ai.agents.guards import same_person
from kangaroo.ai.tools.actions import build_action_tool
from kangaroo.db.records import ActionRecord, EvaluationRecord, ReviewChoice, ReviewRecord
from kangaroo.db.repository import Repository
from kangaroo.models.decision import Operation, ProposedAction, ReviewStatus, Verdict
from kangaroo.models.golden import normalize_label
from kangaroo.policy import Policy


class ReviewError(ValueError):
    """The review can't be accepted as given."""


def outcome_problems(outcome: str, policy: Policy) -> list[str]:
    """Problems with a reviewer-chosen outcome such as `none` or `T2 R2.1 R2.3`."""
    tier, *rules = normalize_label(outcome).split()

    if tier == "none":
        return []

    if tier not in policy.tiers:
        return [f"{tier} is not a tier in policy v{policy.version}."]

    if not rules:
        return ["A violation needs at least one rule."]

    return [
        f"{rule} is not a {tier} rule."
        for rule in rules
        if rule not in policy.rules or policy.rules[rule].tier != tier
    ]


async def execute(
    repo: Repository,
    evaluation_id: uuid.UUID,
    action: ProposedAction | None,
    authorized_by: str,
) -> ActionRecord | None:
    """Run the proposed operation through the write tool. Held cases run nothing."""
    if action is None or action.operation is Operation.HOLD_FOR_REVIEW:
        return None

    draft = action.draft
    tool = build_action_tool(repo, evaluation_id, authorized_by)
    result = await tool.ainvoke(
        {
            "operation": action.operation.value,
            "title": draft.title if draft else action.summary,
            "body": draft.body if draft else action.summary,
        }
    )

    return ActionRecord.model_validate(json.loads(result))


class ReviewService:
    def __init__(self, repo: Repository, policy: Policy) -> None:
        self.repo = repo
        self.policy = policy

    async def _pending(self, evaluation_id: uuid.UUID) -> EvaluationRecord:
        evaluation = await self.repo.get_evaluation(evaluation_id)

        if evaluation is None or evaluation.status != "completed":
            raise ReviewError("Only completed runs can be reviewed.")

        if evaluation.review_status != "pending":
            raise ReviewError(
                f"This run isn't waiting for a reviewer ({evaluation.review_status})."
            )

        return evaluation

    async def _claim(self, evaluation_id: uuid.UUID, status: ReviewStatus) -> None:
        if not await self.repo.claim_review(evaluation_id, status):
            raise ReviewError("Another reviewer already decided this run.")

    async def approve(self, evaluation_id: uuid.UUID, reviewer: str, note: str) -> ReviewRecord:
        evaluation = await self._pending(evaluation_id)

        if evaluation.verdict == Verdict.NEEDS_REVIEW:
            raise ReviewError("The agents didn't settle this case. Choose the outcome instead.")

        if any(same_person(reviewer, p) for p in evaluation.proposers):
            raise ReviewError(f"{reviewer} proposed this action and can't approve it.")

        await self._claim(evaluation_id, "approved")

        try:
            await execute(
                self.repo, evaluation_id, evaluation.proposed_action, authorized_by=reviewer
            )
        except Exception:
            await self.repo.set_review_status(evaluation_id, "pending")
            raise

        review = await self.repo.add_review(evaluation_id, "approve", reviewer, note)
        await self.repo.review_precedent(
            evaluation_id,
            "approved",
            evaluation.label or "",
            evaluation.rule_ids,
            note or evaluation.rationale,
        )

        return review

    async def reject(
        self, evaluation_id: uuid.UUID, reviewer: str, note: str, outcome: str
    ) -> ReviewRecord:
        """Record the reviewer's outcome. The proposed action does not run."""
        await self._pending(evaluation_id)

        if not note.strip():
            raise ReviewError("Give a reason for the outcome you chose.")

        if problems := outcome_problems(outcome, self.policy):
            raise ReviewError(" ".join(problems))

        label = normalize_label(outcome)
        await self._claim(evaluation_id, "rejected")
        review = await self.repo.add_review(evaluation_id, "reject", reviewer, note, label)
        await self.repo.review_precedent(evaluation_id, "corrected", label, label.split()[1:], note)

        return review

    async def decline(self, evaluation_id: uuid.UUID, reviewer: str, note: str) -> ReviewRecord:
        """Don't run the proposed action, without saying what the right outcome was.

        Unlike `reject`, nothing is saved as a human correction: the reviewer only declined.
        """
        await self._pending(evaluation_id)

        if not note.strip():
            raise ReviewError("Give a reason for declining.")

        await self._claim(evaluation_id, "rejected")

        return await self.repo.add_review(evaluation_id, "reject", reviewer, note)

    async def decide(
        self,
        evaluation_id: uuid.UUID,
        reviewer: str,
        decision: ReviewChoice,
        note: str,
        outcome: str | None,
    ) -> ReviewRecord:
        """Approve, reject with an outcome, or decline: a spoken reject has no outcome picker."""
        if decision == "approve":
            return await self.approve(evaluation_id, reviewer, note)

        if outcome is None:
            return await self.decline(evaluation_id, reviewer, note)

        return await self.reject(evaluation_id, reviewer, note, outcome)
