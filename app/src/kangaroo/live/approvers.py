"""Who may approve a run, named in code from the policy's tier table and the case's evidence.

Architecture
------------
    [api/routes/meetings.py]   [api/routes/voice.py]
               |                        |
               +-----------+------------+
                           v
    load_approvers() --> repo.get_case() --> [Postgres]   (the case's evidence)
          |
          v
    approvers_for() --> guards.APPROVERS[tier]   (no rule -> anyone but a proposer)
          |
          +--> _roster(evidence)
          +--> _FITS[tier]: T2 _engineers() | T3 _attendees() | T4 _owners()
          +--> _unique() --> guards.same_person()
          v
    Approvers(rule, names, proposers)
          .proposed() / .allows() / .among()   <-- the routes gate who may decide

    spoken_names()  <-- [api/routes/voice.py]   ("Tom, Priya or Sam")
"""

from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel, JsonValue

from kangaroo.ai.agents.guards import APPROVERS, same_person
from kangaroo.db.records import EvaluationRecord
from kangaroo.db.repository import Repository


class Approvers(BaseModel):
    """`rule` is who the policy wants, in words. `names` are the people on record who fit,
    minus proposers; None when the tier names no one, so anyone but a proposer may decide."""

    rule: str
    names: list[str] | None
    proposers: list[str]

    def proposed(self, person: str) -> bool:
        return any(same_person(person, p) for p in self.proposers)

    def allows(self, person: str) -> bool:
        if self.proposed(person):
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


def _engineers(evidence: dict[str, JsonValue], roster: dict[str, dict[str, Any]]) -> list[str]:
    return [str(v["name"]) for v in roster.values() if v.get("role") == "engineer"]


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


_FITS = {"T2": _engineers, "T3": _attendees, "T4": _owners}


def approvers_for(evaluation: EvaluationRecord, evidence: dict[str, JsonValue]) -> Approvers:
    tier = evaluation.tier or ""
    proposers = list(evaluation.proposers)
    rule = APPROVERS.get(tier)

    if rule is None:
        return Approvers(rule="anyone who is not a proposer", names=None, proposers=proposers)

    approvers = Approvers(rule=rule, names=[], proposers=proposers)
    fits = _FITS[tier](evidence, _roster(evidence))
    approvers.names = [n for n in _unique(fits) if not approvers.proposed(n)]

    return approvers


async def load_approvers(repo: Repository, evaluation: EvaluationRecord) -> Approvers:
    stored = await repo.get_case(evaluation.case_id)

    return approvers_for(evaluation, dict(stored.case.content.evidence) if stored else {})


def spoken_names(names: list[str]) -> str:
    """ "Tom", "Tom or Priya", "Tom, Priya or Sam"."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"
