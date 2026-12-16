"""Loaders for the FP2 data files: corpus, golden labels and seed precedents.

`load_cases` keeps only each case's `id` and `content`, so corpus metadata (seeded
labels, ambiguity and injection tags) never reaches the agents. Golden labels and
corpus tags are for seeding the UI and for scoring only.

Architecture
------------
    function                   reads (from data/)                        returns
    load_cases()           <-- read_jsonl(corpus.jsonl)              --> list[Case] (id+content)
    load_golden_labels()   <-- golden.csv + read_jsonl(corpus.jsonl) --> list[GoldenLabel]
                               (corpus target_tier becomes action_tier)
    golden_case_ids()      <-- golden.csv, case_id column only       --> list[str]
    load_seed_precedents() <-- read_jsonl(precedents_seed.jsonl)     --> list[Precedent]
                               (source="seed")

    callers: [seed.py] load_cases(), load_golden_labels(), load_seed_precedents()
             [evaluation/run.py, evaluation/learning.py] golden_case_ids(), load_cases(),
                 load_seed_precedents()
             [evaluation/score.py, evaluation/learning_score.py] load_golden_labels(),
                 read_jsonl()
"""

import csv
import json
from collections.abc import Iterator
from pathlib import Path

from kangaroo.config import DATA_DIR
from kangaroo.models.case import Case
from kangaroo.models.golden import GoldenLabel
from kangaroo.models.precedent import Precedent

CORPUS_PATH = DATA_DIR / "corpus.jsonl"
GOLDEN_PATH = DATA_DIR / "golden.csv"
SEED_PRECEDENTS_PATH = DATA_DIR / "precedents_seed.jsonl"
# Hand-written meetings for the meeting room's replay list. Not corpus cases: the eval and
# the learning pool never read them.
DEMO_MEETINGS_PATH = DATA_DIR / "demo_meetings.jsonl"


def read_jsonl(path: Path) -> Iterator[dict]:
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def load_cases(path: Path = CORPUS_PATH) -> list[Case]:
    """Every corpus case, keeping only `id` and `content`."""
    return [
        Case.model_validate({"id": raw["id"], "content": raw["content"]})
        for raw in read_jsonl(path)
    ]


def load_demo_meetings(path: Path = DEMO_MEETINGS_PATH) -> list[Case]:
    """The demo meetings, shaped like corpus cases so they replay the same way."""
    return load_cases(path)


def golden_case_ids(path: Path = GOLDEN_PATH) -> list[str]:
    """Only the case IDs from golden.csv; the run script never reads the labels."""
    with path.open(encoding="utf-8", newline="") as f:
        return [row["case_id"] for row in csv.DictReader(f)]


def load_golden_labels(
    golden_path: Path = GOLDEN_PATH, corpus_path: Path = CORPUS_PATH
) -> list[GoldenLabel]:
    """Golden labels plus each case's action tier, for scoring only."""
    action_tiers = {raw["id"]: raw["target_tier"] for raw in read_jsonl(corpus_path)}

    with golden_path.open(encoding="utf-8", newline="") as f:
        return [
            GoldenLabel(
                case_id=row["case_id"],
                final=row["final"],
                notes=row["notes"],
                action_tier=action_tiers[row["case_id"]],
            )
            for row in csv.DictReader(f)
        ]


def load_seed_precedents(path: Path = SEED_PRECEDENTS_PATH) -> list[Precedent]:
    """Team-reviewed starting decisions on non-golden cases."""
    return [Precedent.model_validate({**raw, "source": "seed"}) for raw in read_jsonl(path)]
