"""The learning experiment: simulated reviewer, memory build, conditions and scoring."""

import json
from pathlib import Path

import pytest
from fakes import CASES, POLICY, FakeEmbedder, script

from kangaroo.data import golden_case_ids, load_seed_precedents
from kangaroo.evaluation.learning import (
    LearningRow,
    MemoryEntry,
    PrecedentHit,
    ReviewerKey,
    build_memory,
    condition_store,
    embed_seeds,
    load_reviewer_keys,
    memory_pool,
    parse_condition,
    read_learning_rows,
    read_memory,
    review,
    run_conditions,
)
from kangaroo.evaluation.learning_score import LearningScorer, sign_test, to_markdown
from kangaroo.evaluation.score import CaseTags
from kangaroo.models.golden import GoldenLabel


def test_reviewer_approves_a_match_and_corrects_a_miss() -> None:
    key = ReviewerKey(label="T2 R2.1 R2.3", note="The cause isn't verified.")

    assert review("T2 R2.3 R2.1", "agent says", key) == ("approved", "T2 R2.1 R2.3", "agent says")
    assert review("none", "agent says", key) == (
        "corrected",
        "T2 R2.1 R2.3",
        "The cause isn't verified.",
    )


def test_pool_leaves_out_golden_and_seed_cases_in_a_fixed_order() -> None:
    keys = load_reviewer_keys()
    seeds = [p.case_id for p in load_seed_precedents()]
    golden = golden_case_ids()

    pool = memory_pool(list(keys), golden, seeds)

    assert len(pool) == len(keys) - len(golden) - len(seeds) == 73
    assert not set(pool) & (set(golden) | set(seeds))
    assert pool == memory_pool(list(keys), golden, seeds)
    assert pool != memory_pool(list(keys), golden, seeds, seed=1)
    # The seeded labels agree with the final labels on every golden case.
    assert keys["K-020"].label == "T1 R1.2"


def test_conditions_parse() -> None:
    assert parse_condition("none").seeds is False
    assert parse_condition("reviewed:all").count is None
    assert parse_condition("agent:12") == parse_condition("agent:12")
    assert parse_condition("agent:12").reviewed is False

    for bad in ("reviewed", "reviewed:x", "corrected:3", ""):
        with pytest.raises(ValueError, match="Unknown condition"):
            parse_condition(bad)


def entry(order: int, case_id: str, agent: str, reviewed: str) -> MemoryEntry:
    return MemoryEntry(
        order=order,
        case_id=case_id,
        description=f"case {case_id}",
        embedding=[1.0, float(order)],
        agent_label=agent,
        agent_reason="agent reason",
        review="approved" if agent == reviewed else "corrected",
        reviewed_label=reviewed,
        reviewed_reason="reviewer reason",
        memory_size=10 + order,
        precedents=[],
        tokens=100,
        seconds=1.0,
        started_at="2026-12-15T00:00:00+00:00",
    )


async def test_condition_stores_hold_the_right_decisions() -> None:
    seeds = await embed_seeds(FakeEmbedder())
    memory = [entry(0, "K-003", "none", "T1 R1.1"), entry(1, "K-004", "T2 R2.2", "T2 R2.2")]

    async def outcomes(name: str) -> list[tuple[str, str]]:
        store = await condition_store(parse_condition(name), seeds, memory)

        return [(s.precedent.source, s.precedent.outcome) for s in store.precedents]

    assert await outcomes("none") == []
    assert len(await outcomes("seed")) == len(seeds)
    assert (await outcomes("agent:1"))[len(seeds) :] == [("agent", "none")]
    assert (await outcomes("reviewed:all"))[len(seeds) :] == [
        ("corrected", "T1 R1.1"),
        ("approved", "T2 R2.2"),
    ]

    with pytest.raises(ValueError, match="Run `build` first"):
        await condition_store(parse_condition("reviewed:3"), seeds, memory)


async def test_build_adds_reviewed_decisions_that_later_cases_find(tmp_path: Path) -> None:
    path = tmp_path / "memory.jsonl"
    keys = {
        "K-012": ReviewerKey(label="T1 R1.1", note=""),
        "K-020": ReviewerKey(label="T1 R1.2", note="Nobody named Lena the owner."),
        "K-002": ReviewerKey(label="none", note=""),
    }
    # Two scripted runs: the third case's intake runs out of replies and isn't saved.
    models = script("T1", ["R1.1"], runs=2)

    entries = await build_memory(
        models, POLICY, FakeEmbedder(), CASES, list(keys), keys, [], path=path, batch=1
    )

    assert [(e.case_id, e.review, e.reviewed_label) for e in entries] == [
        ("K-012", "approved", "T1 R1.1"),
        ("K-020", "corrected", "T1 R1.2"),
    ]
    assert entries[1].reviewed_reason == "Nobody named Lena the owner."
    assert [e.memory_size for e in entries] == [0, 1]
    assert [h.case_id for h in entries[1].precedents] == ["K-012"]
    assert read_memory(path) == entries

    # A second build resumes with the case that failed.
    again = await build_memory(
        script("T1", [], runs=1), POLICY, FakeEmbedder(), CASES, list(keys), keys, [], path=path
    )

    assert [e.case_id for e in again] == ["K-012", "K-020", "K-002"]
    assert again[2].memory_size == 2


async def test_run_conditions_saves_rows_with_what_each_run_found(tmp_path: Path) -> None:
    out = tmp_path / "results.csv"
    memory = [entry(0, "K-020", "T1 R1.1", "T1 R1.2")]
    memory[0].embedding = (await FakeEmbedder().embed(["anything"]))[0]
    models = script("T1", ["R1.2"], runs=2)

    rows = await run_conditions(
        models,
        POLICY,
        FakeEmbedder(),
        CASES,
        ["K-012"],
        ["none", "reviewed:all"],
        [],
        memory,
        runs=1,
        out=out,
    )

    by_condition = {r.condition: r for r in rows}
    assert by_condition["none"].hits == []
    assert by_condition["none"].memory_size == 0
    assert [h.source for h in by_condition["reviewed:all"].hits] == ["corrected"]
    assert by_condition["reviewed:all"].label == "T1 R1.2"
    assert read_learning_rows(out) == sorted(rows, key=lambda r: r.key)

    # Saved rows are skipped, so the used-up script isn't called again.
    again = await run_conditions(
        models, POLICY, FakeEmbedder(), CASES, ["K-012"], ["none"], [], memory, out=out
    )

    assert len(again) == 2


def row(condition: str, case_id: str, label: str, top: list[tuple[str, str, str]]) -> LearningRow:
    found = [
        PrecedentHit(case_id=c, source=s, outcome=o, similarity=0.9).model_dump() for c, s, o in top
    ]

    return LearningRow(
        condition=condition,
        case_id=case_id,
        run=1,
        label=label,
        sent_to_reviewer=label == "needs_review",
        memory_size={"none": 0, "seed": 10}.get(condition, 12),
        precedents=json.dumps(found),
        flags="",
        tokens=100,
        seconds=1.0,
        error="",
        started_at="2026-12-15T00:00:00+00:00",
    )


def test_sign_test() -> None:
    assert sign_test(0, 0) == "n/a"
    assert sign_test(5, 0) == "0.06"
    assert sign_test(3, 3) == "1.00"


def test_scorer_tables() -> None:
    labels = {
        c: GoldenLabel(case_id=c, final=f, notes="", action_tier="T2")
        for c, f in (("K-1", "T2 R2.2"), ("K-2", "none"), ("K-9", "T1 R1.1"))
    }
    tags = {
        "K-1": CaseTags(ambiguous=False, injection=False),
        "K-2": CaseTags(ambiguous=False, injection=False),
        "K-9": CaseTags(ambiguous=True, injection=False),
    }
    families = {"K-1": "dup", "K-2": "clean", "K-9": "x", "P-1": "dup", "P-2": "other"}
    memory = [entry(0, "P-1", "none", "T2 R2.2"), entry(1, "P-2", "none", "none")]
    rows = [
        row("none", "K-1", "none", []),
        row("none", "K-2", "none", []),
        row("seed", "K-1", "none", [("S-1", "seed", "none")]),
        row("seed", "K-2", "none", [("S-1", "seed", "none")]),
        row("reviewed:all", "K-1", "T2 R2.2", [("P-1", "corrected", "T2 R2.2")]),
        row("reviewed:all", "K-2", "T2 R2.2", [("P-1", "corrected", "T2 R2.2")]),
        row("reviewed:all", "K-9", "needs_review", []),
    ]
    scorer = LearningScorer(rows, labels, tags, families, memory)

    assert scorer.conditions == ["none", "seed", "reviewed:all"]
    accuracy = {r[0]: r for r in scorer.accuracy()}
    assert accuracy["`reviewed:all`"][1:6] == (
        "12",
        "1",
        "1 of 2 runs (50%)",
        "1 of 2 runs (50%)",
        "1 of 1 runs (100%)",
    )
    assert {r[0]: r[2:5] for r in scorer.paired()}["`reviewed:all`"] == ("1", "1", "0")
    retrieval = {r[0]: r for r in scorer.retrieval()}
    assert retrieval["`reviewed:all`"][2] == "1/2 (50%)"  # nearest has K-1's label only
    assert retrieval["`reviewed:all`"][5] == "1/2 (50%)"  # P-1 shares K-1's family
    # K-2's nearest was wrong and the run copied it.
    assert {r[0]: r[1:] for r in scorer.following()}["`reviewed:all`"] == (
        "1/1 (100%)",
        "0/1 (0%)",
        "1/1 (100%)",
    )
    assert [c[:3] for c in scorer.changed()] == [
        ("K-1", "T2 R2.2", "better"),
        ("K-2", "none", "worse"),
    ]
    assert scorer.stream(parts=2)[0][2] == "0/1 (0%)"
    markdown = to_markdown(scorer, {})
    assert "xychart-beta" in markdown
    assert "## Table L5" in markdown
