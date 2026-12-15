"""Who may approve a run, by tier, from the run and its case's evidence (no model calls)."""

from kangaroo.db.records import EvaluationRecord
from kangaroo.live.approvers import approvers_for, spoken_names

ROSTER = {
    "E01": {"name": "Maya Chen", "role": "engineer", "owner_of": None},
    "E02": {"name": "Dev Patel", "role": "engineer", "owner_of": "checkout"},
    "E03": {"name": "Priya Nair", "role": "designer", "owner_of": None},
    "E04": {"name": "Sam Whitfield", "role": "engineer", "owner_of": "jobs"},
}


def run(tier: str | None, *proposers: str) -> EvaluationRecord:
    return EvaluationRecord.model_construct(tier=tier, proposers=list(proposers))


def test_a_ticket_needs_an_engineer_who_did_not_propose_it() -> None:
    approvers = approvers_for(run("T2", "Maya Chen"), {"roster": ROSTER})

    assert approvers.names == ["Dev Patel", "Sam Whitfield"]
    assert approvers.allows("dev patel")
    assert not approvers.allows("Priya Nair")  # a designer
    assert not approvers.allows("Maya Chen")  # the proposer


def test_a_hold_needs_a_resolved_required_attendee() -> None:
    evidence = {
        "roster": ROSTER,
        "hold_draft": {"required_attendees": ["E01", "E03", "someone from auth"]},
    }

    assert approvers_for(run("T3", "Maya Chen"), evidence).names == ["Priya Nair"]


def test_a_code_change_needs_the_owner_of_what_it_touches() -> None:
    evidence = {"roster": ROSTER, "repository": {"components_touched": ["checkout"]}}

    assert approvers_for(run("T4", "Maya Chen"), evidence).names == ["Dev Patel"]
    # The owner proposed it: no one may approve.
    assert approvers_for(run("T4", "Dev Patel"), evidence).names == []


def test_without_a_tier_rule_anyone_but_a_proposer_decides() -> None:
    approvers = approvers_for(run(None, "Maya Chen"), {"roster": ROSTER})

    assert approvers.names is None
    assert approvers.among(["Maya Chen", "Priya Nair", " "]) == ["Priya Nair"]


def test_spoken_names() -> None:
    assert spoken_names(["Dev"]) == "Dev"
    assert spoken_names(["Dev", "Sam"]) == "Dev or Sam"
    assert spoken_names(["Dev", "Sam", "Priya"]) == "Dev, Sam or Priya"
