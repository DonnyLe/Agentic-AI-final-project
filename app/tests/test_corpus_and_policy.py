import json

import pytest

from kangaroo.data import CORPUS_PATH, load_cases, load_demo_meetings, load_golden_labels
from kangaroo.policy import load_policy, parse_policy

METADATA_KEYS = {
    "seeded_tier",
    "seeded_rules",
    "ambiguous",
    "injection",
    "generated_by",
    "reviewed_by",
    "target_tier",
    "ambiguity_type",
    "scenario_family",
    "generation_note",
    "review_status",
}
CONTENT_KEYS = {
    "meeting_id",
    "meeting_type",
    "meeting_date",
    "meeting_weekday",
    "meeting_timezone",
    "segments",
    "candidate_action",
    "evidence",
}


def test_loads_every_case_without_metadata() -> None:
    cases = load_cases()

    assert len(cases) == 122

    for case in cases:
        dumped = case.model_dump(mode="json")

        assert dumped.keys() == {"id", "content"}
        assert dumped["content"].keys() == CONTENT_KEYS


def test_source_corpus_really_has_metadata() -> None:
    # Guards the test above: it only means something if the source has these keys.
    first = json.loads(CORPUS_PATH.read_text(encoding="utf-8").splitlines()[0])

    assert first.keys() >= METADATA_KEYS


def test_demo_meetings_are_not_corpus_cases() -> None:
    demos = load_demo_meetings()
    corpus_ids = {case.id for case in load_cases()}

    assert [case.id for case in demos] == ["D-001"]
    assert not corpus_ids & {case.id for case in demos}

    for case in demos:
        roster = case.content.evidence["roster"]
        assert isinstance(roster, dict)
        assert {s.speaker_id for s in case.content.segments} <= roster.keys()


def test_golden_labels() -> None:
    labels = load_golden_labels()

    assert len(labels) == 39
    assert {label.case_id: label.final for label in labels}["K-054"] == "T2 R2.3"


def test_policy_has_fourteen_rules_across_four_tiers() -> None:
    policy = load_policy()

    assert policy.version == "1.4"
    assert len(policy.rules) == 14
    assert {rule.tier for rule in policy.rules.values()} == {"T1", "T2", "T3", "T4"}
    assert policy.rules["R2.3"].name == "Third-party attribution"
    assert [rule.id for rule in policy.rules_for("T1")] == ["R1.1", "R1.2", "R1.3"]


def test_policy_has_a_tier_table() -> None:
    policy = load_policy()

    assert list(policy.tiers) == ["T1", "T2", "T3", "T4"]
    assert policy.tiers["T2"].name == "Ticket"
    assert "link to the existing duplicate" in policy.tiers["T2"].default_action
    assert "component owner" in policy.tiers["T4"].approval


def test_policy_without_tier_table_is_rejected() -> None:
    rules_only = "**Version 9.9 · effective today**\n\n**R1.1 · Rule.** Text."

    with pytest.raises(ValueError, match="tier table"):
        parse_policy(rules_only)


def test_policy_without_rules_is_rejected() -> None:
    with pytest.raises(ValueError, match="missing"):
        parse_policy("# empty")
