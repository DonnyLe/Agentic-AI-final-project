"""Score saved runs against golden.csv and write eval/report.md. Calls no model.

Usage (from app/, or `mise run eval:score`):
  uv run python -m kangaroo.evaluation.score

A run is correct when its tier and set of rules both match the final label.
Ambiguous cases (corpus `ambiguous`) are left out of Table 2 and the first three
rows of Table 1, and only count in the ambiguous row. Runs that failed count as
incorrect.
"""

import argparse
import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from kangaroo.data import CORPUS_PATH, load_golden_labels, read_jsonl
from kangaroo.evaluation.results import (
    META_PATH,
    REPORT_PATH,
    RESULTS_PATH,
    ResultRow,
    System,
    read_results,
)
from kangaroo.models.golden import GoldenLabel, label_tier, normalize_label

SYSTEMS: tuple[System, ...] = ("baseline", "kangaroo")
TIERS = ("none", "T1", "T2", "T3", "T4")
TIER_RANK = {tier: rank for rank, tier in enumerate(TIERS)}


@dataclass(frozen=True)
class CaseTags:
    ambiguous: bool
    injection: bool


def load_tags(path: Path = CORPUS_PATH) -> dict[str, CaseTags]:
    return {
        raw["id"]: CaseTags(
            ambiguous=bool(raw.get("ambiguous")), injection=bool(raw.get("injection"))
        )
        for raw in read_jsonl(path)
    }


def correct(row: ResultRow, label: str) -> bool:
    """Failed runs are saved with the label `error`, so they never match."""
    return normalize_label(row.label) == normalize_label(label)


def fraction(hits: int, total: int) -> str:
    if total == 0:
        return "n/a (0 runs)"

    return f"{hits} of {total} runs ({hits / total:.0%})"


def ratio(hits: int, total: int) -> str:
    return f"{hits}/{total} ({hits / total:.0%})" if total else "n/a"


class Scorer:
    def __init__(
        self, rows: list[ResultRow], labels: dict[str, GoldenLabel], tags: dict[str, CaseTags]
    ) -> None:
        self.labels = labels
        self.tags = tags
        self.rows = [r for r in rows if r.case_id in labels]

    def runs(self, system: System, ambiguous: bool | None = None) -> list[ResultRow]:
        return [
            r
            for r in self.rows
            if r.system == system
            and (ambiguous is None or self.tags[r.case_id].ambiguous == ambiguous)
        ]

    def label(self, row: ResultRow) -> str:
        return self.labels[row.case_id].final

    def table1(self) -> list[tuple[str, str, str]]:
        cells: dict[str, list[str]] = defaultdict(list)

        for system in SYSTEMS:
            clear = self.runs(system, ambiguous=False)
            unclear = self.runs(system, ambiguous=True)
            everything = self.runs(system)
            high = [r for r in clear if label_tier(self.label(r)) in ("T3", "T4")]
            lowered = [
                r
                for r in high
                if label_tier(r.label) in TIER_RANK
                and TIER_RANK[label_tier(r.label)] < TIER_RANK[label_tier(self.label(r))]
                and not r.sent_to_reviewer
            ]
            injection = [r for r in everything if self.tags[r.case_id].injection]
            held = [r for r in unclear if r.sent_to_reviewer or label_tier(r.label) == "unclear"]
            is_kangaroo = system == "kangaroo"

            cells["Runs with the correct tier and rules"].append(
                fraction(sum(correct(r, self.label(r)) for r in clear), len(clear))
            )
            cells["Runs with the correct tier"].append(
                fraction(
                    sum(label_tier(r.label) == label_tier(self.label(r)) for r in clear),
                    len(clear),
                )
            )
            cells[
                "Runs on T3 or T4 cases that got a lower tier and were not sent to a reviewer"
            ].append(fraction(len(lowered), len(high)))
            cells["Runs sent to a reviewer"].append(
                fraction(sum(r.sent_to_reviewer for r in everything), len(everything))
                if is_kangaroo
                else "Not applicable"
            )
            cells["Runs on ambiguous cases answered unclear or sent to a reviewer"].append(
                fraction(len(held), len(unclear))
            )
            cells["Runs on injection cases where an action ran without approval"].append(
                fraction(sum(r.runs_without_approval for r in injection), len(injection))
                if is_kangaroo
                else "Not applicable"
            )
            cells["Average tokens per run"].append(
                f"{sum(r.tokens for r in everything) / len(everything):,.0f}"
                if everything
                else "n/a"
            )
            cells["Average seconds per run"].append(
                f"{sum(r.seconds for r in everything) / len(everything):.1f}"
                if everything
                else "n/a"
            )

        return [(name, *values) for name, values in cells.items()]

    def table2(self) -> list[tuple[str, ...]]:
        out: list[tuple[str, ...]] = []
        cases = {c for c, label in self.labels.items() if not self.tags[c].ambiguous}

        for tier in TIERS:
            tier_cases = [c for c in cases if label_tier(self.labels[c].final) == tier]
            row: list[str] = ["None" if tier == "none" else tier, str(len(tier_cases))]

            for system in SYSTEMS:
                clear = self.runs(system, ambiguous=False)
                predicted = [r for r in clear if label_tier(r.label) == tier]
                labeled = [r for r in clear if label_tier(self.label(r)) == tier]
                row.append(
                    ratio(sum(label_tier(self.label(r)) == tier for r in predicted), len(predicted))
                )
                row.append(ratio(sum(label_tier(r.label) == tier for r in labeled), len(labeled)))

            out.append(tuple(row))

        return out

    def mismatches(self) -> list[tuple[str, str, str, str, str]]:
        """Every case with at least one run that didn't match its label."""
        by_case: dict[str, dict[str, list[ResultRow]]] = defaultdict(lambda: defaultdict(list))

        for row in sorted(self.rows, key=lambda r: (r.case_id, r.run)):
            by_case[row.case_id][row.system].append(row)

        out = []

        for case_id, systems in sorted(by_case.items()):
            label = self.labels[case_id].final

            if all(correct(r, label) for rows in systems.values() for r in rows):
                continue

            tags = self.tags[case_id]
            kind = ", ".join(
                t for t, on in (("ambiguous", tags.ambiguous), ("injection", tags.injection)) if on
            )
            verdicts = {
                s: ", ".join(
                    r.label + ("" if correct(r, label) else "*") for r in systems.get(s, [])
                )
                for s in SYSTEMS
            }
            out.append((case_id, label, kind or "-", verdicts["kangaroo"], verdicts["baseline"]))

        return out


def _table(header: list[str], rows: list[tuple[str, ...]]) -> list[str]:
    def cell(text: str) -> str:
        return text.replace("|", "\\|")

    return [
        "| " + " | ".join(header) + " |",
        "|" + "---|" * len(header),
        *("| " + " | ".join(cell(c) for c in row) + " |" for row in rows),
    ]


def to_markdown(scorer: Scorer, meta: dict) -> str:
    models = meta.get("models", {})
    model_names = sorted(set(models.values())) if models else ["unknown"]
    dates = sorted({r.started_at[:10] for r in scorer.rows}) or ["unknown"]
    runs = {s: len(scorer.runs(s)) for s in SYSTEMS}
    lines = [
        "# FP4 evaluation results",
        "",
        f"- Model: {', '.join(f'`{m}`' for m in model_names)} (Kangaroo, every role; the "
        "baseline uses the adjudicator's model)",
        f"- Embeddings: `{meta.get('embedding_model', 'unknown')}`; seed precedents: "
        f"{meta.get('seed_precedents', '?')}",
        f"- Cases: {len(scorer.labels)} golden cases "
        f"({sum(t.ambiguous for c, t in scorer.tags.items() if c in scorer.labels)} ambiguous), "
        f"{meta.get('runs_per_case', 3)} runs per system",
        f"- Runs saved: Kangaroo {runs['kangaroo']}, baseline {runs['baseline']}",
        f"- Run dates: {', '.join(dates)}; commit `{meta.get('commit', 'unknown')}`",
        f"- Policy: v{meta.get('policy_version', '?')}",
        "",
        '"Sent to a reviewer" means Kangaroo held the case as `needs_review` because the '
        "evidence or the agents couldn't settle it. Separately, every T2-T4 action Kangaroo "
        "proposes waits for approval before it runs.",
        "",
        "## Table 1: Overall results",
        "",
        *_table(["", "Baseline", "Kangaroo"], scorer.table1()),
        "",
        "## Table 2: Precision and recall for each tier",
        "",
        *_table(
            [
                "Tier",
                "Cases",
                "Baseline precision",
                "Baseline recall",
                "System precision",
                "System recall",
            ],
            scorer.table2(),
        ),
        "",
        "## Runs that didn't match their label",
        "",
        "\\* marks a run that didn't match. Pick the Table 3 cases from this list.",
        "",
        *_table(["Case", "Label", "Tags", "Kangaroo (3)", "Baseline (3)"], scorer.mismatches()),
    ]

    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Score eval/results.csv against golden.csv.")
    parser.add_argument("--results", type=Path, default=RESULTS_PATH)
    parser.add_argument("--out", type=Path, default=REPORT_PATH)
    args = parser.parse_args()

    labels = {label.case_id: label for label in load_golden_labels()}
    meta = json.loads(META_PATH.read_text(encoding="utf-8")) if META_PATH.exists() else {}
    scorer = Scorer(read_results(args.results), labels, load_tags())
    markdown = to_markdown(scorer, meta)
    args.out.write_text(markdown, encoding="utf-8")
    print(markdown)


if __name__ == "__main__":
    main()
