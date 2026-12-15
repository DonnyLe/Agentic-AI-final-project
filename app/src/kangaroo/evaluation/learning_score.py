"""Score the learning experiment and write eval/learning/report.md. Calls no model.

A run is correct when its tier and set of rules match the final label, as in score.py.
Accuracy counts the clear golden cases; ambiguous ones count only in the "held" column.
Failed runs count as incorrect.

Architecture
------------
    [mise eval:learning:score] python -m kangaroo.evaluation.learning_score
            |
            v
    main()
      +--> data.load_golden_labels()     <-- [data/golden.csv, data/corpus.jsonl]
      +--> learning.read_learning_rows() <-- [eval/learning/results.csv]
      +--> learning.read_memory()        <-- [eval/learning/memory.jsonl]
      +--> score.load_tags()             <-- [data/corpus.jsonl]
      +--> load_families()               <-- [data/corpus.jsonl]
      +--> meta                          <-- [eval/learning/run_meta.json]
      |
      +--> LearningScorer(rows, labels, tags, families, memory)
      |      conditions sorted by condition_order() --> learning.parse_condition()
      |      accuracy()   Table L1  (entries() gives the Corrected column)
      |      paired()     Table L2  per_case() against `seed` --> sign_test()
      |      retrieval()  Table L3  precedent hits against the golden label (_agrees())
      |      following()  Table L4  did the run copy the nearest past decision?
      |      stream()     Table L5  memory entries in build order
      |      changed()    cases that moved between `seed` and best_reviewed()
      |      chart()      Mermaid xychart of accuracy against memory size
      |        (all built on runs(), label() and right() --> correct())
      |
      +--> to_markdown() --> _table() per table --> [eval/learning/report.md] and stdout

    Paths default to eval/learning/ and follow --dir. Uses score.fraction() and average().
"""

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

from kangaroo.data import CORPUS_PATH, load_golden_labels, read_jsonl
from kangaroo.evaluation.learning import (
    LEARNING_DIR,
    MEMORY_PATH,
    META_PATH,
    REPORT_PATH,
    RESULTS_PATH,
    LearningRow,
    MemoryEntry,
    parse_condition,
    read_learning_rows,
    read_memory,
)
from kangaroo.evaluation.score import CaseTags, average, fraction, load_tags
from kangaroo.models.golden import GoldenLabel, label_tier, normalize_label

BASE = "seed"


def condition_order(name: str) -> tuple[int, float]:
    """none, seed, then reviewed:K and agent:K by K, with `all` last."""
    if name in ("none", "seed"):
        return (0 if name == "none" else 1, 0)

    condition = parse_condition(name)
    count = math.inf if condition.count is None else condition.count

    return (2 if condition.reviewed else 3, count)


def load_families(path: Path = CORPUS_PATH) -> dict[str, str]:
    return {raw["id"]: raw.get("scenario_family") or "" for raw in read_jsonl(path)}


def sign_test(better: int, worse: int) -> str:
    """Two-sided exact sign test on cases that got better versus worse."""
    n = better + worse

    if n == 0:
        return "n/a"

    tail = sum(math.comb(n, i) for i in range(min(better, worse) + 1)) / 2**n

    return f"{min(1.0, 2 * tail):.2f}"


def correct(row: LearningRow, label: str) -> bool:
    """Failed runs are saved with the label `error`, so they never match."""
    return normalize_label(row.label) == normalize_label(label)


def percent(hits: int, total: int) -> str:
    return f"{hits}/{total} ({hits / total:.0%})" if total else "n/a"


class LearningScorer:
    def __init__(
        self,
        rows: list[LearningRow],
        labels: dict[str, GoldenLabel],
        tags: dict[str, CaseTags],
        families: dict[str, str],
        memory: list[MemoryEntry],
    ) -> None:
        self.labels = labels
        self.tags = tags
        self.families = families
        self.memory = memory
        self.rows = [r for r in rows if r.case_id in labels]
        self.conditions = sorted({r.condition for r in self.rows}, key=condition_order)

    def runs(self, condition: str, ambiguous: bool | None = None) -> list[LearningRow]:
        return [
            r
            for r in self.rows
            if r.condition == condition
            and (ambiguous is None or self.tags[r.case_id].ambiguous == ambiguous)
        ]

    def label(self, row: LearningRow) -> str:
        return self.labels[row.case_id].final

    def right(self, row: LearningRow) -> bool:
        return correct(row, self.label(row))

    def entries(self, condition: str) -> list[MemoryEntry]:
        """The memory entries a condition searched (none for `none` and `seed`)."""
        parsed = parse_condition(condition)

        if parsed.reviewed is None:
            return []

        return self.memory if parsed.count is None else self.memory[: parsed.count]

    # --- Table L1 ---------------------------------------------------------------------

    def accuracy(self) -> list[tuple[str, ...]]:
        out = []

        for name in self.conditions:
            clear = self.runs(name, ambiguous=False)
            unclear = self.runs(name, ambiguous=True)
            everything = self.runs(name)
            sizes = sorted({r.memory_size for r in everything})
            held = [r for r in unclear if r.sent_to_reviewer or label_tier(r.label) == "unclear"]
            corrected = (
                str(sum(e.review == "corrected" for e in self.entries(name)))
                if parse_condition(name).reviewed
                else "-"
            )
            out.append(
                (
                    f"`{name}`",
                    "/".join(map(str, sizes)),
                    corrected,
                    fraction(sum(map(self.right, clear)), len(clear)),
                    fraction(
                        sum(label_tier(r.label) == label_tier(self.label(r)) for r in clear),
                        len(clear),
                    ),
                    fraction(len(held), len(unclear)),
                    fraction(sum(r.sent_to_reviewer for r in everything), len(everything)),
                    average([r.tokens for r in everything], ",.0f"),
                )
            )

        return out

    # --- Table L2 ---------------------------------------------------------------------

    def per_case(self, condition: str) -> dict[str, float]:
        """Share of runs correct for each clear case."""
        tally: dict[str, list[bool]] = defaultdict(list)

        for row in self.runs(condition, ambiguous=False):
            tally[row.case_id].append(self.right(row))

        return {case: sum(hits) / len(hits) for case, hits in tally.items()}

    def paired(self) -> list[tuple[str, ...]]:
        if BASE not in self.conditions:
            return []

        base = self.per_case(BASE)
        out = []

        for name in self.conditions:
            if name == BASE:
                continue

            other = self.per_case(name)
            shared = base.keys() & other.keys()
            better = sum(other[c] > base[c] for c in shared)
            worse = sum(other[c] < base[c] for c in shared)
            out.append(
                (
                    f"`{name}`",
                    str(len(shared)),
                    str(better),
                    str(worse),
                    str(len(shared) - better - worse),
                    sign_test(better, worse),
                )
            )

        return out

    # --- Table L3 ---------------------------------------------------------------------

    def retrieval(self) -> list[tuple[str, ...]]:
        out = []

        for name in self.conditions:
            if name == "none":
                continue

            found = [r for r in self.runs(name) if r.hits]
            same_label = [r for r in found if self._agrees(r.hits[0].outcome, r)]
            any_label = [r for r in found if any(self._agrees(h.outcome, r) for h in r.hits)]
            any_tier = [
                r
                for r in found
                if any(label_tier(h.outcome) == label_tier(self.label(r)) for h in r.hits)
            ]
            family = [
                r for r in found if self.families.get(r.hits[0].case_id) == self.families[r.case_id]
            ]
            saw_correction = [r for r in found if any(h.source == "corrected" for h in r.hits)]
            top = [r.hits[0].similarity or 0.0 for r in found]
            out.append(
                (
                    f"`{name}`",
                    str(len(found)),
                    percent(len(same_label), len(found)),
                    percent(len(any_label), len(found)),
                    percent(len(any_tier), len(found)),
                    percent(len(family), len(found)),
                    average(top, ".2f"),
                    percent(len(saw_correction), len(found)),
                )
            )

        return out

    def _agrees(self, outcome: str, row: LearningRow) -> bool:
        return normalize_label(outcome) == normalize_label(self.label(row))

    # --- Table L4 ---------------------------------------------------------------------

    def following(self) -> list[tuple[str, ...]]:
        out = []

        for name in self.conditions:
            found = [r for r in self.runs(name, ambiguous=False) if r.hits]

            if name == "none" or not found:
                continue

            good = [r for r in found if self._agrees(r.hits[0].outcome, r)]
            bad = [r for r in found if not self._agrees(r.hits[0].outcome, r)]
            copied = [
                r for r in bad if normalize_label(r.label) == normalize_label(r.hits[0].outcome)
            ]
            out.append(
                (
                    f"`{name}`",
                    percent(sum(map(self.right, good)), len(good)),
                    percent(sum(map(self.right, bad)), len(bad)),
                    percent(len(copied), len(bad)),
                )
            )

        return out

    # --- Table L5 ---------------------------------------------------------------------

    def stream(self, parts: int = 4) -> list[tuple[str, ...]]:
        """Kangaroo's own accuracy on the memory pool as the memory grew."""
        n = len(self.memory)

        if n == 0:
            return []

        out = []

        for part in range(parts):
            chunk = self.memory[part * n // parts : (part + 1) * n // parts]

            if not chunk:
                continue

            approved = sum(e.review == "approved" for e in chunk)
            out.append(
                (
                    f"{chunk[0].order + 1}-{chunk[-1].order + 1}",
                    f"{chunk[0].memory_size}-{chunk[-1].memory_size}",
                    percent(approved, len(chunk)),
                    str(len(chunk) - approved),
                    average([e.tokens for e in chunk], ",.0f"),
                )
            )

        return out

    # --- Changed cases and chart ------------------------------------------------------

    def best_reviewed(self) -> str | None:
        reviewed = [c for c in self.conditions if c.startswith("reviewed:")]

        return reviewed[-1] if reviewed else None

    def changed(self) -> list[tuple[str, ...]]:
        """Cases whose accuracy differs between `seed` and the largest reviewed memory."""
        other = self.best_reviewed()

        if other is None or BASE not in self.conditions:
            return []

        base, after = self.per_case(BASE), self.per_case(other)
        out = []

        for case in sorted(base.keys() & after.keys()):
            if base[case] == after[case]:
                continue

            label = self.labels[case].final
            runs = {
                name: [r for r in self.runs(name) if r.case_id == case] for name in (BASE, other)
            }
            top = runs[other][0].hits[:1] if runs[other] else []
            out.append(
                (
                    case,
                    label,
                    "better" if after[case] > base[case] else "worse",
                    self._labels(runs[BASE], label),
                    self._labels(runs[other], label),
                    f"{top[0].case_id} ({top[0].source}, {top[0].outcome})" if top else "-",
                )
            )

        return out

    @staticmethod
    def _labels(rows: list[LearningRow], label: str) -> str:
        return ", ".join(r.label + ("" if correct(r, label) else "*") for r in rows)

    def chart(self) -> list[str]:
        """A Mermaid line chart of accuracy against memory size for seed and reviewed:K."""
        points = []

        for name in self.conditions:
            if name != BASE and not name.startswith("reviewed:"):
                continue

            clear = self.runs(name, ambiguous=False)

            if clear:
                size = max(r.memory_size for r in clear)
                points.append((size, round(100 * sum(map(self.right, clear)) / len(clear))))

        if len(points) < 2:
            return []

        points.sort()

        return [
            "```mermaid",
            "xychart-beta",
            '    title "Correct tier and rules on clear golden cases"',
            f'    x-axis "Past decisions in memory" [{", ".join(str(s) for s, _ in points)}]',
            '    y-axis "Runs correct (%)" 0 --> 100',
            f"    line [{', '.join(str(a) for _, a in points)}]",
            "```",
        ]


def _table(header: list[str], rows: list[tuple[str, ...]]) -> list[str]:
    if not rows:
        return ["No runs yet."]

    return [
        "| " + " | ".join(header) + " |",
        "|" + "---|" * len(header),
        *("| " + " | ".join(c.replace("|", "\\|") for c in row) + " |" for row in rows),
    ]


def to_markdown(scorer: LearningScorer, meta: dict) -> str:
    models = sorted(set(meta.get("models", {}).values())) or ["unknown"]
    clear = sum(not scorer.tags[c].ambiguous for c in scorer.labels)
    corrected = sum(e.review == "corrected" for e in scorer.memory)
    best = scorer.best_reviewed() or "-"
    chart = scorer.chart()
    chart = [*chart, ""] if chart else []
    lines = [
        "# Learning from reviewer corrections",
        "",
        f"- Model: {', '.join(f'`{m}`' for m in models)}; embeddings: "
        f"`{meta.get('embedding_model', 'unknown')}`; top {meta.get('precedent_count', '?')} "
        "past decisions per run",
        f"- Memory: {meta.get('seed_precedents', '?')} seed precedents plus {len(scorer.memory)} "
        f"pool cases in build order (seed {meta.get('order_seed', '?')}), {corrected} of them "
        "corrected by the simulated reviewer",
        f"- Test: {len(scorer.labels)} golden cases ({clear} clear), "
        f"{meta.get('runs_per_case', '?')} run(s) per case and condition",
        f"- Build: {meta.get('build_date', '-')} at `{meta.get('build_commit', '-')}`; test: "
        f"{meta.get('test_date', '-')} at `{meta.get('test_commit', '-')}`",
        "",
        "Conditions: `none` searches no past decisions; `seed` searches the seed precedents "
        "(Kangaroo's default); `reviewed:K` adds the first K pool decisions after the reviewer "
        "approved or corrected them; `agent:K` adds the same K decisions as the agent made them, "
        "unreviewed. Golden cases are never in the memory.",
        "",
        "## Table L1: Accuracy by memory",
        "",
        *_table(
            [
                "Condition",
                "Past decisions",
                "Corrected",
                "Correct tier and rules",
                "Correct tier",
                "Ambiguous held",
                "Sent to reviewer",
                "Avg tokens",
            ],
            scorer.accuracy(),
        ),
        "",
        *chart,
        f"## Table L2: Clear cases that changed against `{BASE}`",
        "",
        "A case is better when more of its runs are correct than under `seed`. p is a "
        "two-sided exact sign test over the cases that changed.",
        "",
        *_table(["Condition", "Cases", "Better", "Worse", "Same", "p"], scorer.paired()),
        "",
        "## Table L3: What precedent search found",
        "",
        *_table(
            [
                "Condition",
                "Runs with past decisions",
                "Nearest has the golden label",
                "Any has the golden label",
                "Any has the golden tier",
                "Nearest from the same scenario family",
                "Nearest similarity",
                "Saw a reviewer correction",
            ],
            scorer.retrieval(),
        ),
        "",
        "## Table L4: Does the adjudicator follow the nearest past decision?",
        "",
        "Clear cases only. A wrong nearest decision that the run copied is how a bad memory "
        "spreads.",
        "",
        *_table(
            [
                "Condition",
                "Correct when the nearest is right",
                "Correct when the nearest is wrong",
                "Copied the wrong nearest label",
            ],
            scorer.following(),
        ),
        "",
        "## Table L5: Kangaroo on the memory pool while the memory grew",
        "",
        "Accuracy here is against the pool's seeded labels, which match the final label on "
        "every golden case.",
        "",
        *_table(
            ["Pool cases", "Past decisions", "Approved", "Corrected", "Avg tokens"],
            scorer.stream(),
        ),
        "",
        f"## Cases that changed between `{BASE}` and `{best}`",
        "",
        "\\* marks a run that didn't match its label.",
        "",
        *_table(
            [
                "Case",
                "Label",
                "Change",
                BASE,
                best,
                "Nearest past decision",
            ],
            scorer.changed(),
        ),
    ]

    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Score the learning experiment.")
    parser.add_argument(
        "--dir", type=Path, default=LEARNING_DIR, help="where `learning` saved its files"
    )
    args = parser.parse_args()

    meta_path = args.dir / META_PATH.name
    labels = {label.case_id: label for label in load_golden_labels()}
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    scorer = LearningScorer(
        read_learning_rows(args.dir / RESULTS_PATH.name),
        labels,
        load_tags(),
        load_families(),
        read_memory(args.dir / MEMORY_PATH.name),
    )
    markdown = to_markdown(scorer, meta)
    args.dir.mkdir(parents=True, exist_ok=True)
    (args.dir / REPORT_PATH.name).write_text(markdown, encoding="utf-8")
    print(markdown)


if __name__ == "__main__":
    main()
