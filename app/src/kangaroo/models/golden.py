"""Golden labels and scoring. Used by the UI and the eval only, never by agents.

Architecture
------------
    [data.py] load_golden_labels() --> GoldenLabel

    [ai/agents/runner.py] --> matches_golden(decision, golden)
                                --> normalize_label() on both labels, then compare
    [evaluation/score.py, learning.py, learning_score.py]
                          --> label_tier() --> normalize_label() --> tier, "none" or "unclear"
    [review.py, evaluation/*] --> normalize_label()
"""

from pydantic import BaseModel

from kangaroo.models.case import Tier
from kangaroo.models.decision import Decision


class GoldenLabel(BaseModel):
    case_id: str
    final: str
    notes: str
    # Tier of the case's candidate action (corpus `target_tier`). A clean T3 case
    # is labeled `none`, so the label alone doesn't say what kind of action it was.
    action_tier: Tier


def normalize_label(label: str) -> str:
    """Same label in a canonical form: tier first, rules sorted."""
    parts = label.split()

    if not parts or parts[0] == "none":
        return "none"

    return " ".join([parts[0], *sorted(parts[1:])])


def label_tier(label: str) -> str:
    """`none`, a tier such as `T2`, or `unclear` for anything that isn't a ruling."""
    first = normalize_label(label).split()[0]

    return first if first == "none" or first in {"T1", "T2", "T3", "T4"} else "unclear"


def matches_golden(decision: Decision, golden: GoldenLabel) -> bool:
    """A decision is correct when its tier and set of rules match the final label."""
    return normalize_label(decision.label) == normalize_label(golden.final)
