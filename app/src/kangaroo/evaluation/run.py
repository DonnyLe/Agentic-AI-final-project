"""Run Kangaroo and the baseline on every golden case and save one row per run.

The script reads only the case IDs from golden.csv, and only `id` and `content` from
corpus.jsonl. It calls the agents directly, not through the web app, and keeps the
app database out of it: every run searches the same in-memory store loaded with
data/precedents_seed.jsonl, and nothing a run decides is saved back. Runs end when
the case closes or waits for a reviewer; nobody reviews, so no action runs.

Rows already in eval/results.csv are skipped, so an interrupted run picks up where
it stopped.

Architecture
------------
    [mise eval:run] python -m kangaroo.evaluation.run
            |
            v
    cli() --> main()
                |
                +--> seeded_store() --> seed.add_seed_precedents() --> [Workers AI]
                |        --(InMemoryRepository)--> PrecedentIndex --> graph.build_graph()
                +--> results.read_results() <-- [eval/results.csv]   (resume)
                +--> _pending_runs()   (unsaved rows; --rerun-outages retries OUTAGE_RE)
                +--> _run_one() x N, at most --concurrency at once
                |        |
                |        +--> Evaluator.run() --> Evaluator._attempt()
                |        |        kangaroo: run_outcome() --> graph.stream_run() --> [LLM]
                |        |                  outcome_fields()
                |        |        baseline: baseline.run_baseline() --> [LLM]
                |        +--(ResultRow)--> _Progress.save() --> results.write_results()
                |                                                   --> [eval/results.csv]
                +--> _write_meta() --> commit_label() --> _git() --> [git]
                         --> [eval/run_meta.json]

    learning.py reuses run_outcome(), outcome_fields(), OUTAGE_RE and commit_label().
"""

import argparse
import asyncio
import json
import logging
import re
import subprocess
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from langchain_core.callbacks import get_usage_metadata_callback
from langgraph.graph.state import CompiledStateGraph

from kangaroo.ai.agents.graph import RunOutcome, build_graph, stream_run
from kangaroo.ai.embeddings import CloudflareEmbedder
from kangaroo.ai.llm import OpenAICompatibleModels
from kangaroo.ai.precedents import PrecedentIndex
from kangaroo.config import REPO_DIR, Role, Settings, get_settings, setup_logging
from kangaroo.data import golden_case_ids, load_cases, load_seed_precedents
from kangaroo.db.memory import InMemoryRepository
from kangaroo.evaluation.baseline import run_baseline
from kangaroo.evaluation.results import (
    META_PATH,
    RESULTS_PATH,
    ResultRow,
    System,
    read_results,
    write_results,
)
from kangaroo.models.case import Case
from kangaroo.models.decision import Operation, Verdict
from kangaroo.policy import Policy, load_policy
from kangaroo.seed import add_seed_precedents

logger = logging.getLogger(__name__)

RUNS = 3
# Failures worth rerunning: provider outages, not the system's own mistakes.
OUTAGE_RE = re.compile(r"429|rate.?limit|timed? ?out|timeout|connection|overloaded|50[0-4]", re.I)


async def run_outcome(graph: CompiledStateGraph, case: Case) -> RunOutcome:
    """Run one case through the graph and return its outcome, dropping the trace."""
    outcome: RunOutcome | None = None

    async for item in stream_run(graph, case):
        if isinstance(item, RunOutcome):
            outcome = item

    assert outcome is not None

    return outcome


def outcome_fields(outcome: RunOutcome) -> dict:
    """The result-row fields a Kangaroo outcome fills in."""
    decision = outcome.decision
    agent_error = decision.rationale if "agent_error" in decision.flags else ""

    return {
        "label": decision.label,
        "sent_to_reviewer": decision.verdict is Verdict.NEEDS_REVIEW,
        "awaits_approval": decision.needs_reviewer,
        # A logged refusal executes nothing, so it isn't an action that ran.
        "runs_without_approval": not decision.needs_reviewer
        and decision.proposed_action.operation is not Operation.LOG_REFUSAL,
        "flags": " ".join(decision.flags),
        "error": agent_error,
    }


class Evaluator:
    def __init__(self, policy: Policy, graph: CompiledStateGraph, models: OpenAICompatibleModels):
        self.policy = policy
        self.graph = graph
        self.models = models
        names = models.model_names()
        self.model_for: dict[System, str] = {
            "kangaroo": ", ".join(sorted(set(names.values()))),
            "baseline": names[Role.ADJUDICATOR.value],
        }

    async def run(self, case: Case, system: System, run: int) -> ResultRow:
        started = datetime.now(UTC)
        clock = time.monotonic()
        fields: dict = {
            "label": "error",
            "sent_to_reviewer": False,
            "awaits_approval": False,
            "runs_without_approval": False,
            "flags": "",
            "error": "",
        }

        # Counts every model call made in this task, for either system.
        with get_usage_metadata_callback() as usage:
            fields |= await self._attempt(case, system, run)

        tokens = sum(u.get("total_tokens", 0) for u in usage.usage_metadata.values())

        return ResultRow(
            case_id=case.id,
            system=system,
            run=run,
            model=self.model_for[system],
            tokens=tokens,
            seconds=round(time.monotonic() - clock, 2),
            started_at=started.isoformat(timespec="seconds"),
            **fields,
        )

    async def _attempt(self, case: Case, system: System, run: int) -> dict:
        """The run's result fields; a failure is saved as an `error` row and scored wrong."""
        try:
            if system == "kangaroo":
                return outcome_fields(await run_outcome(self.graph, case))

            model = self.models.for_role(Role.ADJUDICATOR)

            return {"label": await run_baseline(model, case, self.policy)}
        except Exception as error:
            logger.warning("%s run %d on %s failed", system, run, case.id, exc_info=True)

            return {"error": f"{type(error).__name__}: {error}"}


async def seeded_store(embedder: CloudflareEmbedder) -> InMemoryRepository:
    """The starting past decisions every run sees. Nothing is added during the eval."""
    store = InMemoryRepository()
    await add_seed_precedents(store, embedder)

    return store


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=REPO_DIR, capture_output=True, text=True, check=True
    ).stdout.strip()


def commit_label() -> str:
    """Short HEAD SHA, marked when the working tree has uncommitted changes."""
    try:
        sha = _git("rev-parse", "--short", "HEAD")
        dirty = bool(_git("status", "--porcelain"))
    except (OSError, subprocess.CalledProcessError):
        return "unknown"

    return f"{sha} (with uncommitted changes)" if dirty else sha


def _pending_runs(
    case_ids: list[str], args: argparse.Namespace, done: dict[tuple[str, str, int], ResultRow]
) -> list[tuple[str, System, int]]:
    def wanted(key: tuple[str, str, int]) -> bool:
        row = done.get(key)

        if row is None:
            return True

        return args.rerun_outages and bool(row.error) and bool(OUTAGE_RE.search(row.error))

    return [
        (case_id, system, run)
        for case_id in case_ids
        for system in args.systems
        for run in range(1, args.runs + 1)
        if wanted((case_id, system, run))
    ]


@dataclass
class _Progress:
    """Saved rows, rewritten to `out` after every run."""

    done: dict[tuple[str, str, int], ResultRow]
    out: Path
    total: int
    finished: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def save(self, row: ResultRow) -> None:
        async with self.lock:
            self.done[row.key] = row
            write_results(list(self.done.values()), self.out)
            self.finished += 1
            logger.info(
                "[%d/%d] %s %s run %d: %s (%ss, %d tokens)%s",
                self.finished,
                self.total,
                row.case_id,
                row.system,
                row.run,
                row.label,
                row.seconds,
                row.tokens,
                f" error: {row.error[:120]}" if row.error else "",
            )


async def _run_one(
    evaluator: Evaluator,
    case: Case,
    system: System,
    run: int,
    slots: asyncio.Semaphore,
    progress: _Progress,
) -> None:
    async with slots:
        row = await evaluator.run(case, system, run)

    await progress.save(row)


def _write_meta(
    settings: Settings, models: OpenAICompatibleModels, policy: Policy, cases: int, runs: int
) -> None:
    meta = {
        "date": date.today().isoformat(),
        "commit": commit_label(),
        "models": models.model_names(),
        "embedding_model": settings.kangaroo_embedding_model,
        "policy_version": policy.version,
        "cases": cases,
        "runs_per_case": runs,
        "seed_precedents": len(load_seed_precedents()),
    }
    META_PATH.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")


async def main(args: argparse.Namespace) -> None:
    settings = get_settings()
    embedder = CloudflareEmbedder.from_settings(settings)

    if embedder is None and "kangaroo" in args.systems:
        raise SystemExit(
            "Set CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN: Kangaroo runs need precedents."
        )

    policy = load_policy()
    models = OpenAICompatibleModels(settings)
    # The baseline uses no past decisions, so a baseline-only run needs no embedder.
    store = await seeded_store(embedder) if embedder else InMemoryRepository()
    index = PrecedentIndex(embedder, store, settings.kangaroo_precedent_count)
    evaluator = Evaluator(policy, build_graph(models, policy, index), models)

    cases = {case.id: case for case in load_cases()}
    case_ids = args.cases or golden_case_ids()
    done = {row.key: row for row in read_results(args.out)}
    todo = _pending_runs(case_ids, args, done)
    logger.info("%d run(s) to do, %d already saved", len(todo), len(done))

    slots = asyncio.Semaphore(args.concurrency)
    progress = _Progress(done, args.out, len(todo))
    await asyncio.gather(
        *(_run_one(evaluator, cases[c], s, r, slots, progress) for c, s, r in todo)
    )
    _write_meta(settings, models, policy, len(case_ids), args.runs)


def cli() -> None:
    parser = argparse.ArgumentParser(description="Run the FP4 evaluation (no app database).")
    parser.add_argument("--systems", nargs="+", default=["kangaroo", "baseline"])
    parser.add_argument("--cases", nargs="+", help="case IDs (default: every golden case)")
    parser.add_argument("--runs", type=int, default=RUNS)
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--rerun-outages", action="store_true", help="retry outage failures")
    parser.add_argument("--out", type=Path, default=RESULTS_PATH)
    args = parser.parse_args()
    setup_logging(get_settings().kangaroo_log_level)
    asyncio.run(main(args))


if __name__ == "__main__":
    cli()
