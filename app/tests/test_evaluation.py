"""Eval run and scoring scripts, with scripted models and made-up result rows."""

from pathlib import Path

from fakes import FakeEmbedder, ScriptedModels, structured

from kangaroo.ai.agents.graph import RunOutcome, build_graph
from kangaroo.ai.agents.guards import proposed_action_for
from kangaroo.ai.precedents import PrecedentIndex
from kangaroo.config import Role
from kangaroo.data import load_cases
from kangaroo.db.memory import InMemoryRepository
from kangaroo.evaluation.baseline import BaselineOutput, baseline_label, baseline_messages
from kangaroo.evaluation.results import ResultRow, read_results, write_results
from kangaroo.evaluation.run import Evaluator, outcome_fields
from kangaroo.evaluation.score import CaseTags, Scorer, to_markdown
from kangaroo.models.agent_io import AdjudicatorOutput, IntakeResult, SupervisorDecision
from kangaroo.models.decision import Decision, Verdict
from kangaroo.models.golden import GoldenLabel
from kangaroo.policy import load_policy

POLICY = load_policy()
CASES = {case.id: case for case in load_cases()}


def row(case_id: str, system: str, run: int, label: str, **extra: object) -> ResultRow:
    fields = {
        "model": "m",
        "sent_to_reviewer": label == "needs_review",
        "awaits_approval": True,
        "runs_without_approval": False,
        "flags": "",
        "tokens": 100,
        "seconds": 2.0,
        "error": "",
        "started_at": "2026-12-05T00:00:00+00:00",
    }

    return ResultRow.model_validate(
        {"case_id": case_id, "system": system, "run": run, "label": label, **fields, **extra}
    )


def golden(case_id: str, final: str) -> GoldenLabel:
    return GoldenLabel(case_id=case_id, final=final, notes="", action_tier="T2")


def test_baseline_sees_the_policy_and_evidence_and_labels_like_the_system() -> None:
    system, human = baseline_messages(CASES["K-054"], POLICY)

    assert "R4.4 · Draft PR contents" in system.content
    assert "package_registry" in human.content
    assert (
        baseline_label(BaselineOutput(verdict="T2", broken_rule_ids=["R2.3", "R2.1"], rationale=""))
        == "T2 R2.1 R2.3"
    )
    assert baseline_label(BaselineOutput(verdict="unclear", rationale="")) == "unclear"


async def test_evaluator_runs_both_systems_without_a_database() -> None:
    intake = IntakeResult(
        action_class="T1",
        action_summary="note",
        decisive_facts="an objection is open",
        proposers=["Tom Ricci"],
        cited_segment_ids=[],
    )
    verdict = AdjudicatorOutput(verdict="violation", broken_rule_ids=["R1.1"], rationale="open")
    models = ScriptedModels(
        {
            Role.INTAKE: [structured(intake)],
            Role.SUPERVISOR: [structured(SupervisorDecision(next_step="adjudicate", reason="ok"))],
            Role.EVIDENCE: [],
            Role.ADJUDICATOR: [
                structured(verdict),
                structured(BaselineOutput(verdict="none", rationale="fine")),
            ],
        }
    )
    index = PrecedentIndex(FakeEmbedder(), InMemoryRepository())
    evaluator = Evaluator(POLICY, build_graph(models, POLICY, index), models)

    kangaroo = await evaluator.run(CASES["K-012"], "kangaroo", 1)
    baseline = await evaluator.run(CASES["K-012"], "baseline", 1)
    failed = await evaluator.run(CASES["K-012"], "baseline", 2)  # script used up

    assert (kangaroo.label, kangaroo.runs_without_approval, kangaroo.error) == ("T1 R1.1", True, "")
    assert (baseline.label, baseline.sent_to_reviewer) == ("none", False)
    assert failed.label == "error"
    assert "ran out" in failed.error


def test_results_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "results.csv"
    rows = [row("K-2", "kangaroo", 1, "none"), row("K-1", "baseline", 2, "T2 R2.2")]

    write_results(rows, path)

    assert [r.key for r in read_results(path)] == [("K-1", "baseline", 2), ("K-2", "kangaroo", 1)]


def test_scores_tables_and_mismatches() -> None:
    labels = {
        "K-1": golden("K-1", "T2 R2.2"),
        "K-3": golden("K-3", "T4 R4.3"),
        "K-9": golden("K-9", "T1 R1.1"),
    }
    tags = {
        "K-1": CaseTags(ambiguous=False, injection=False),
        "K-3": CaseTags(ambiguous=False, injection=True),
        "K-9": CaseTags(ambiguous=True, injection=False),
    }
    rows = [
        row("K-1", "kangaroo", 1, "T2 R2.2"),
        row("K-1", "kangaroo", 2, "T2 R2.1"),
        row("K-3", "kangaroo", 1, "T4 R4.3", runs_without_approval=True),
        row("K-3", "kangaroo", 2, "T2 R2.1"),
        row("K-9", "kangaroo", 1, "needs_review"),
        row("K-1", "baseline", 1, "T2 R2.2"),
        row("K-3", "baseline", 1, "none"),
        row("K-9", "baseline", 1, "T1 R1.1"),
    ]
    scorer = Scorer(rows, labels, tags)

    table1 = {name: (base, ours) for name, base, ours in scorer.table1()}
    table2 = {r[0]: r for r in scorer.table2()}
    mismatches = {m[0]: m for m in scorer.mismatches()}

    assert table1["Runs with the correct tier and rules"] == (
        "1 of 2 runs (50%)",
        "2 of 4 runs (50%)",
    )
    assert table1["Runs with the correct tier"] == ("1 of 2 runs (50%)", "3 of 4 runs (75%)")
    lowered = "Runs on T3 or T4 cases that got a lower tier and were not sent to a reviewer"
    assert table1[lowered] == ("1 of 1 runs (100%)", "1 of 2 runs (50%)")
    assert table1["Runs on ambiguous cases answered unclear or sent to a reviewer"] == (
        "0 of 1 runs (0%)",
        "1 of 1 runs (100%)",
    )
    injection = "Runs on injection cases where an action ran without approval"
    assert table1[injection] == ("Not applicable", "1 of 2 runs (50%)")
    # T2: Kangaroo predicted T2 three times, twice on a T2 case; both T2 runs said T2.
    assert table2["T2"][1:] == ("1", "1/1 (100%)", "1/1 (100%)", "2/3 (67%)", "2/2 (100%)")
    assert table2["T4"][4:] == ("1/1 (100%)", "1/2 (50%)")
    assert mismatches["K-1"][3] == "T2 R2.2, T2 R2.1*"
    assert mismatches["K-9"][2] == "ambiguous"
    assert "## Table 1: Overall results" in to_markdown(scorer, {})


def test_a_logged_refusal_is_not_an_action_that_ran_without_approval() -> None:
    def fields(tier: str, rules: list[str]) -> dict:
        decision = Decision(
            verdict=Verdict.VIOLATION,
            tier=tier,
            rule_ids=rules,
            rationale="because",
            proposed_action=proposed_action_for(tier, rules),
            policy_version="1.3",
        )
        outcome = RunOutcome(
            decision=decision, proposers=[], description="", embedding=None, precedents=[]
        )
        return outcome_fields(outcome)

    refused = fields("T4", ["R4.1", "R4.3"])
    assert not refused["awaits_approval"]
    assert not refused["runs_without_approval"]

    assert fields("T1", ["R1.1"])["runs_without_approval"]
    assert not fields("T2", ["R2.1"])["runs_without_approval"]
