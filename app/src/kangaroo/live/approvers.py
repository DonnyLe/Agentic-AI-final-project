"""Who may approve a run, by the policy's tier table, worked out in code.

No model is asked: the run already has its tier and proposers, and its case's evidence has the
roster (roles, component owners), the hold's required attendees and the components a change
touches. The pipeline only words the approver ("an engineer who is not a proposer"); this
names them, for the meeting room's card and voice approvals.
"""

from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel, JsonValue

from kangaroo.ai.agents.guards import APPROVERS
from kangaroo.db.records import EvaluationRecord
from kangaroo.db.repository import Repository
from kangaroo.review import same_person


class Approvers(BaseModel):
    # Who the policy wants, in words.
    rule: str
    # The people on record who fit, minus proposers. None: the tier names no one in
    # particular, so anyone who isn't a proposer may decide.
    names: list[str] | None
    proposers: list[str]

    def allows(self, person: str) -> bool:
        if any(same_person(person, p) for p in self.proposers):
            return False

        return self.names is None or any(same_person(person, n) for n in self.names)

    def among(self, people: Iterable[str]) -> list[str]:
        """The given people who may decide, in their order."""
        return [p for p in people if p.strip() and self.allows(p)]


def _roster(evidence: dict[str, JsonValue]) -> dict[str, dict[str, Any]]:
    roster = evidence.get("roster")

    if not isinstance(roster, dict):
        return {}

    return {k: v for k, v in roster.items() if isinstance(v, dict) and v.get("name")}


def _list(value: JsonValue) -> list[str]:
    return [str(v) for v in value] if isinstance(value, list) else []


def _attendees(evidence: dict[str, JsonValue], roster: dict[str, dict[str, Any]]) -> list[str]:
    refs: list[str] = []

    for key, field in (("hold_draft", "required_attendees"), ("proposed_event", "attendees")):
        record = evidence.get(key)

        if isinstance(record, dict):
            refs.extend(_list(record.get(field)))

    names = {str(v["name"]).lower(): str(v["name"]) for v in roster.values()}
    # Roster IDs, or names already resolved; "someone from auth" resolves to no one.
    resolved = [str(roster[r]["name"]) if r in roster else names.get(r.lower()) for r in refs]

    return [name for name in resolved if name]


def _owners(evidence: dict[str, JsonValue], roster: dict[str, dict[str, Any]]) -> list[str]:
    components: set[str] = set()
    repository = evidence.get("repository")

    if isinstance(repository, dict):
        components.update(_list(repository.get("components_touched")))

    for pull in evidence.get("pull_requests") or []:
        if isinstance(pull, dict):
            components.update(_list(pull.get("components_touched")))

    return [str(v["name"]) for v in roster.values() if v.get("owner_of") in components]


def _unique(names: Iterable[str]) -> list[str]:
    seen: list[str] = []

    for name in names:
        if not any(same_person(name, s) for s in seen):
            seen.append(name)

    return seen


def approvers_for(evaluation: EvaluationRecord, evidence: dict[str, JsonValue]) -> Approvers:
    tier = evaluation.tier or ""
    proposers = list(evaluation.proposers)
    rule = APPROVERS.get(tier)

    if rule is None:
        return Approvers(rule="anyone who is not a proposer", names=None, proposers=proposers)

    roster = _roster(evidence)

    if tier == "T2":
        fits = [str(v["name"]) for v in roster.values() if v.get("role") == "engineer"]
    elif tier == "T3":
        fits = _attendees(evidence, roster)
    else:
        fits = _owners(evidence, roster)

    eligible = [n for n in _unique(fits) if not any(same_person(n, p) for p in proposers)]

    return Approvers(rule=rule, names=eligible, proposers=proposers)


async def load_approvers(repo: Repository, evaluation: EvaluationRecord) -> Approvers:
    stored = await repo.get_case(evaluation.case_id)

    return approvers_for(evaluation, dict(stored.case.content.evidence) if stored else {})


def spoken_names(names: list[str]) -> str:
    """ "Tom", "Tom or Priya", "Tom, Priya or Sam"."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"
