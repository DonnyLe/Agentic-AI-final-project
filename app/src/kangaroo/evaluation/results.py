"""One saved row per run, shared by the run and scoring scripts."""

import csv
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from kangaroo.config import REPO_DIR

EVAL_DIR = REPO_DIR / "eval"
RESULTS_PATH = EVAL_DIR / "results.csv"
META_PATH = EVAL_DIR / "run_meta.json"
REPORT_PATH = EVAL_DIR / "report.md"

type System = Literal["kangaroo", "baseline"]


class ResultRow(BaseModel):
    case_id: str
    system: System
    run: int
    model: str
    # Golden-label format: `none`, `T2 R2.2`, or `needs_review` / `unclear` / `error`.
    label: str
    # The case was held for a reviewer because it couldn't be settled (Kangaroo's
    # needs_review). The baseline has no reviewer, so this is always false for it.
    sent_to_reviewer: bool
    # The proposed action waits for reviewer approval before anything runs.
    awaits_approval: bool
    # The proposed action would run with no approval (T1 notes, refusal logs).
    runs_without_approval: bool
    flags: str
    tokens: int
    seconds: float
    error: str
    started_at: str

    @property
    def key(self) -> tuple[str, str, int]:
        return (self.case_id, self.system, self.run)


FIELDS = list(ResultRow.model_fields)


def read_results(path: Path = RESULTS_PATH) -> list[ResultRow]:
    if not path.exists():
        return []

    with path.open(encoding="utf-8", newline="") as f:
        return [ResultRow.model_validate(row) for row in csv.DictReader(f)]


def write_results(rows: list[ResultRow], path: Path = RESULTS_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(rows, key=lambda r: (r.case_id, r.system, r.run))
    tmp = path.with_suffix(".tmp")

    with tmp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(row.model_dump(mode="json") for row in ordered)

    tmp.replace(path)
