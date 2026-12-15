"""Does Kangaroo get better as reviewers correct it? Build a memory, then test against it.

`build` runs Kangaroo over the memory pool: the corpus cases that are neither golden cases
nor seed precedents, in a fixed shuffled order. Each case searches the memory built so
far, the way a deployment would. A simulated reviewer then checks the decision against
the case's seeded label (which matches the final label on every golden case): it
approves a correct decision and corrects a wrong one to the seeded label, giving the
case's generation note as the reason. Each entry keeps both the agent's own decision and
the reviewed one in eval/learning/memory.jsonl, so the test can use either.

`test` runs Kangaroo on the golden cases under memory conditions:

    none          no past decisions at all
    seed          the seed precedents only (what the main eval runs)
    agent:K       seed + the first K memory entries, with the agent's unreviewed decisions
    reviewed:K    seed + the first K memory entries, after the reviewer

K is a number or `all`. Golden cases never enter the memory, so a test case can't find its
own label. Only the simulated reviewer reads the seeded labels; the agents see a case's
`id` and `content` as always, and past decisions only through precedent search.

Both commands resume: `build` skips cases already in the memory and `test` skips saved rows.

Architecture
------------
    [mise eval:learning:build|test] python -m kangaroo.evaluation.learning build|test
            |
            v
    cli() --> parse_condition() (validates --conditions) --> main()
                |
                +--> embed_seeds(): data.load_seed_precedents()
                |        --> embedder.embed() --> [Workers AI]
                |
                +-- build --> load_reviewer_keys() <-- [data/corpus.jsonl]  (seeded labels)
                |             memory_pool()   (corpus - golden - seeds, shuffled)
                |             build_memory()
                |               +--> read_memory() <-- [memory.jsonl]   (resume)
                |               +--> condition_store("reviewed:all") --> PrecedentIndex
                |               |        --> graph.build_graph()
                |               +--> per batch: timed_run() --> run.run_outcome() --> [LLM]
                |               +--> outage()?  not saved; the next build retries it
                |               +--> _entry() --> review() --(MemoryEntry)--> append_memory()
                |               |                                         --> [memory.jsonl]
                |               +--> store.add_precedent(entry.precedent(reviewed=True))
                |
                +-- test ---> read_memory() <-- [memory.jsonl]
                |             run_conditions()
                |               +--> per condition: parse_condition() --> condition_store()
                |               |        --> PrecedentIndex --> graph.build_graph()
                |               +--> read_learning_rows() <-- [results.csv]   (resume)
                |               +--> _warn_stale(), pending()
                |               +--> per run: timed_run() --> learning_row()
                |                        --(LearningRow)--> write_learning_rows()
                |                                               --> [results.csv]
                |
                +--> _write_meta() --> run.commit_label() --> [run_meta.json]

    Files live in eval/learning/ (or --dir). learning_score.py reads them back through
    read_memory(), read_learning_rows() and META_PATH.
"""

import argparse
import asyncio
import json
import logging
import random
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal

from langchain_core.callbacks import get_usage_metadata_callback
from langgraph.graph.state import CompiledStateGraph
from pydantic import BaseModel

from kangaroo.ai.agents.graph import RunOutcome, build_graph
from kangaroo.ai.embeddings import CloudflareEmbedder, Embedder
from kangaroo.ai.llm import ModelProvider, OpenAICompatibleModels
from kangaroo.ai.precedents import PrecedentIndex
from kangaroo.config import Settings, get_settings, setup_logging
from kangaroo.data import (
    CORPUS_PATH,
    golden_case_ids,
    load_cases,
    load_seed_precedents,
    read_jsonl,
)
from kangaroo.db.memory import InMemoryRepository
from kangaroo.evaluation.results import EVAL_DIR, read_rows, write_rows
from kangaroo.evaluation.run import OUTAGE_RE, commit_label, outcome_fields, run_outcome
from kangaroo.models.case import Case
from kangaroo.models.golden import label_tier, normalize_label
from kangaroo.models.precedent import Precedent
from kangaroo.policy import Policy, load_policy

logger = logging.getLogger(__name__)

LEARNING_DIR = EVAL_DIR / "learning"
MEMORY_PATH = LEARNING_DIR / "memory.jsonl"
RESULTS_PATH = LEARNING_DIR / "results.csv"
META_PATH = LEARNING_DIR / "run_meta.json"
REPORT_PATH = LEARNING_DIR / "report.md"

ORDER_SEED = 4973
DEFAULT_CONDITIONS = ["none", "seed", "agent:all", "reviewed:all"]

type Review = Literal["approved", "corrected"]


# --- The simulated reviewer ---------------------------------------------------------


@dataclass(frozen=True)
class ReviewerKey:
    """What the simulated reviewer knows about a pool case: its seeded label and why."""

    label: str
    note: str


def load_reviewer_keys(path: Path = CORPUS_PATH) -> dict[str, ReviewerKey]:
    keys = {}

    for raw in read_jsonl(path):
        tier = raw["seeded_tier"]
        label = normalize_label(" ".join([tier, *raw["seeded_rules"]]))
        keys[raw["id"]] = ReviewerKey(label=label, note=raw.get("generation_note") or "")

    return keys


def review(agent_label: str, agent_reason: str, key: ReviewerKey) -> tuple[Review, str, str]:
    """Approve a decision that matches the key; otherwise correct it to the key's label."""
    if normalize_label(agent_label) == key.label:
        return "approved", key.label, agent_reason

    return "corrected", key.label, key.note or f"The correct outcome is {key.label}."


def memory_pool(
    keys: Sequence[str], golden: Sequence[str], seeds: Sequence[str], seed: int = ORDER_SEED
) -> list[str]:
    """Pool cases in the fixed order the memory is built in."""
    held_out = set(golden) | set(seeds)
    pool = sorted(k for k in keys if k not in held_out)
    random.Random(seed).shuffle(pool)

    return pool


# --- Memory entries -------------------------------------------------------------------


class PrecedentHit(BaseModel):
    """A past decision a run retrieved, kept small for the results file."""

    case_id: str
    source: str
    outcome: str
    similarity: float | None


def hits(precedents: list[Precedent]) -> list[PrecedentHit]:
    return [
        PrecedentHit(
            case_id=p.case_id,
            source=p.source,
            outcome=p.outcome,
            similarity=round(p.similarity, 4) if p.similarity is not None else None,
        )
        for p in precedents
    ]


class MemoryEntry(BaseModel):
    """One pool case after Kangaroo decided it and the simulated reviewer looked at it."""

    order: int
    case_id: str
    description: str
    embedding: list[float]
    agent_label: str
    agent_reason: str
    review: Review
    reviewed_label: str
    reviewed_reason: str
    # What the run saw and cost while the memory was being built.
    memory_size: int
    precedents: list[PrecedentHit]
    tokens: int
    seconds: float
    started_at: str

    def precedent(self, reviewed: bool) -> Precedent:
        label = self.reviewed_label if reviewed else self.agent_label

        return Precedent(
            case_id=self.case_id,
            description=self.description,
            outcome=label,
            rule_ids=rule_ids(label),
            reason=self.reviewed_reason if reviewed else self.agent_reason,
            source=self.review if reviewed else "agent",
        )


def rule_ids(label: str) -> list[str]:
    """The rules in a label; `none`, `needs_review` and the like have none."""
    return normalize_label(label).split()[1:] if label_tier(label) != "unclear" else []


def read_memory(path: Path = MEMORY_PATH) -> list[MemoryEntry]:
    if not path.exists():
        return []

    entries = [MemoryEntry.model_validate(raw) for raw in read_jsonl(path)]

    return sorted(entries, key=lambda e: e.order)


def append_memory(entry: MemoryEntry, path: Path = MEMORY_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("a", encoding="utf-8") as f:
        f.write(entry.model_dump_json() + "\n")


# --- Stores ---------------------------------------------------------------------------

type Embedded = list[tuple[Precedent, list[float]]]


async def embed_seeds(embedder: Embedder) -> Embedded:
    precedents = load_seed_precedents()
    vectors = await embedder.embed([p.description for p in precedents])

    return list(zip(precedents, vectors, strict=True))


@dataclass(frozen=True)
class Condition:
    name: str
    seeds: bool
    # None: no memory entries. Otherwise which decisions the entries carry.
    reviewed: bool | None = None
    # How many memory entries, in build order; None means all of them.
    count: int | None = None


def parse_condition(name: str) -> Condition:
    if name in ("none", "seed"):
        return Condition(name, seeds=name == "seed")

    kind, _, count = name.partition(":")

    if kind not in ("agent", "reviewed") or not (count == "all" or count.isdigit()):
        raise ValueError(f"Unknown condition {name!r}: use none, seed, agent:K or reviewed:K.")

    return Condition(
        name,
        seeds=True,
        reviewed=kind == "reviewed",
        count=None if count == "all" else int(count),
    )


async def condition_store(
    condition: Condition, seeds: Embedded, entries: list[MemoryEntry]
) -> InMemoryRepository:
    """The past decisions a test run under `condition` can find. Every one is shared."""
    store = InMemoryRepository()
    pairs: Embedded = list(seeds) if condition.seeds else []

    if condition.reviewed is not None:
        chosen = entries if condition.count is None else entries[: condition.count]

        if condition.count is not None and condition.count > len(entries):
            raise ValueError(
                f"{condition.name} needs {condition.count} memory entries; "
                f"the memory has {len(entries)}. Run `build` first."
            )

        pairs += [(e.precedent(condition.reviewed), e.embedding) for e in chosen]

    for precedent, vector in pairs:
        await store.add_precedent(precedent, vector)

    return store


# --- Timed runs -------------------------------------------------------------------------


@dataclass
class TimedRun:
    outcome: RunOutcome | None
    error: str
    tokens: int
    seconds: float
    started_at: str


async def timed_run(graph: CompiledStateGraph, case: Case) -> TimedRun:
    started = datetime.now(UTC).isoformat(timespec="seconds")
    clock = time.monotonic()
    outcome, error = None, ""

    with get_usage_metadata_callback() as usage:
        try:
            outcome = await run_outcome(graph, case)
        except Exception as exc:
            logger.warning("run on %s failed", case.id, exc_info=True)
            error = f"{type(exc).__name__}: {exc}"

    tokens = sum(u.get("total_tokens", 0) for u in usage.usage_metadata.values())

    return TimedRun(outcome, error, tokens, round(time.monotonic() - clock, 2), started)


def outage(run: TimedRun) -> str:
    """Why a run should be retried later instead of saved, or "" to save it."""
    if run.outcome is None:
        return run.error or "no outcome"

    fields = outcome_fields(run.outcome)

    if fields["error"] and OUTAGE_RE.search(fields["error"]):
        return fields["error"]

    return "" if run.outcome.description else "the run ended before precedent search"


# --- build ------------------------------------------------------------------------------


async def build_memory(
    models: ModelProvider,
    policy: Policy,
    embedder: Embedder,
    cases: dict[str, Case],
    pool: list[str],
    keys: dict[str, ReviewerKey],
    seeds: Embedded,
    *,
    path: Path = MEMORY_PATH,
    batch: int = 2,
    limit: int | None = None,
    precedent_count: int = 3,
) -> list[MemoryEntry]:
    """Decide and review pool cases in order, adding each to the memory; return the memory.

    Cases run `batch` at a time, and each batch sees the memory as it stood when the batch
    started. A run that hit an outage isn't saved, so the next build retries it.
    """
    entries = read_memory(path)
    store = await condition_store(parse_condition("reviewed:all"), seeds, entries)
    graph = build_graph(models, policy, PrecedentIndex(embedder, store, precedent_count))
    done = {e.case_id for e in entries}
    todo = [c for c in pool if c not in done][:limit]
    logger.info("%d pool case(s) to add, %d already in memory", len(todo), len(entries))

    for start in range(0, len(todo), batch):
        chunk = todo[start : start + batch]
        size = len(store.precedents)
        runs = await asyncio.gather(*(timed_run(graph, cases[c]) for c in chunk))

        for case_id, run in zip(chunk, runs, strict=True):
            if reason := outage(run):
                logger.warning("%s not added (retry with another build): %s", case_id, reason)
                continue

            entry = _entry(len(entries), case_id, run, size, keys[case_id])
            append_memory(entry, path)
            entries.append(entry)
            await store.add_precedent(entry.precedent(reviewed=True), entry.embedding)
            logger.info(
                "[%d/%d] %s: agent %s, %s %s",
                len(entries),
                len(pool),
                case_id,
                entry.agent_label,
                entry.review,
                entry.reviewed_label,
            )

    return entries


def _entry(order: int, case_id: str, run: TimedRun, size: int, key: ReviewerKey) -> MemoryEntry:
    assert run.outcome is not None
    outcome = run.outcome
    decision = outcome.decision
    verdict, label, reason = review(decision.label, decision.rationale, key)

    return MemoryEntry(
        order=order,
        case_id=case_id,
        description=outcome.description,
        embedding=outcome.embedding or [],
        agent_label=normalize_label(decision.label),
        agent_reason=decision.rationale,
        review=verdict,
        reviewed_label=label,
        reviewed_reason=reason,
        memory_size=size,
        precedents=hits(outcome.precedents),
        tokens=run.tokens,
        seconds=run.seconds,
        started_at=run.started_at,
    )


# --- test -------------------------------------------------------------------------------


class LearningRow(BaseModel):
    condition: str
    case_id: str
    run: int
    # Golden-label format, or `needs_review` / `unclear` / `error`.
    label: str
    sent_to_reviewer: bool
    # Past decisions the run could search.
    memory_size: int
    # JSON list of PrecedentHit, nearest first.
    precedents: str
    flags: str
    tokens: int
    seconds: float
    error: str
    started_at: str

    @property
    def key(self) -> tuple[str, str, int]:
        return (self.condition, self.case_id, self.run)

    @property
    def hits(self) -> list[PrecedentHit]:
        return [PrecedentHit.model_validate(h) for h in json.loads(self.precedents or "[]")]


def read_learning_rows(path: Path = RESULTS_PATH) -> list[LearningRow]:
    return read_rows(path, LearningRow)


def write_learning_rows(rows: list[LearningRow], path: Path = RESULTS_PATH) -> None:
    ordered = sorted(rows, key=lambda r: r.key)
    write_rows(ordered, path, list(LearningRow.model_fields))


def learning_row(condition: str, case_id: str, run: int, size: int, timed: TimedRun) -> LearningRow:
    fields = {"label": "error", "sent_to_reviewer": False, "flags": "", "error": timed.error}
    found: list[PrecedentHit] = []

    if timed.outcome is not None:
        found = hits(timed.outcome.precedents)
        result = outcome_fields(timed.outcome)
        fields = {k: result[k] for k in ("label", "sent_to_reviewer", "flags", "error")}

    return LearningRow(
        condition=condition,
        case_id=case_id,
        run=run,
        memory_size=size,
        precedents=json.dumps([h.model_dump() for h in found]),
        tokens=timed.tokens,
        seconds=timed.seconds,
        started_at=timed.started_at,
        **fields,
    )


def pending(
    conditions: list[str],
    case_ids: list[str],
    runs: int,
    done: dict[tuple[str, str, int], LearningRow],
    rerun_outages: bool,
) -> list[tuple[str, str, int]]:
    def wanted(key: tuple[str, str, int]) -> bool:
        row = done.get(key)

        if row is None:
            return True

        return rerun_outages and bool(row.error) and bool(OUTAGE_RE.search(row.error))

    return [
        (condition, case_id, run)
        for condition in conditions
        for case_id in case_ids
        for run in range(1, runs + 1)
        if wanted((condition, case_id, run))
    ]


async def run_conditions(
    models: ModelProvider,
    policy: Policy,
    embedder: Embedder,
    cases: dict[str, Case],
    case_ids: list[str],
    conditions: list[str],
    seeds: Embedded,
    entries: list[MemoryEntry],
    *,
    runs: int = 1,
    concurrency: int = 2,
    out: Path = RESULTS_PATH,
    rerun_outages: bool = False,
    precedent_count: int = 3,
) -> list[LearningRow]:
    """Run every case under every condition `runs` times and save one row per run."""
    graphs: dict[str, tuple[CompiledStateGraph, int]] = {}

    for name in conditions:
        store = await condition_store(parse_condition(name), seeds, entries)
        index = PrecedentIndex(embedder, store, precedent_count)
        graphs[name] = (build_graph(models, policy, index), len(store.precedents))

    done = {row.key: row for row in read_learning_rows(out)}
    _warn_stale(list(done.values()), graphs)
    todo = pending(conditions, case_ids, runs, done, rerun_outages)
    logger.info("%d run(s) to do, %d already saved", len(todo), len(done))
    slots = asyncio.Semaphore(concurrency)
    lock = asyncio.Lock()
    finished = 0

    async def one(condition: str, case_id: str, run: int) -> None:
        nonlocal finished
        graph, size = graphs[condition]

        async with slots:
            timed = await timed_run(graph, cases[case_id])

        row = learning_row(condition, case_id, run, size, timed)

        async with lock:
            done[row.key] = row
            write_learning_rows(list(done.values()), out)
            finished += 1
            logger.info(
                "[%d/%d] %s %s run %d: %s%s",
                finished,
                len(todo),
                condition,
                case_id,
                run,
                row.label,
                f" error: {row.error[:120]}" if row.error else "",
            )

    await asyncio.gather(*(one(c, k, r) for c, k, r in todo))

    return list(done.values())


def _warn_stale(rows: list[LearningRow], graphs: dict[str, tuple[CompiledStateGraph, int]]) -> None:
    """Saved rows ran with another memory size, e.g. `reviewed:all` before the build grew."""
    for name, (_, size) in graphs.items():
        sizes = {r.memory_size for r in rows if r.condition == name} - {size}

        if sizes:
            logger.warning(
                "saved %s rows searched %s past decisions; it now has %d. Delete those rows "
                "from the results file to rerun them.",
                name,
                ", ".join(map(str, sorted(sizes))),
                size,
            )


# --- CLI --------------------------------------------------------------------------------


def _write_meta(settings: Settings, models: OpenAICompatibleModels, args: argparse.Namespace):
    path = args.dir / META_PATH.name
    meta = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    meta |= {
        "models": models.model_names(),
        "embedding_model": settings.kangaroo_embedding_model,
        "precedent_count": settings.kangaroo_precedent_count,
        "seed_precedents": len(load_seed_precedents()),
        f"{args.command}_date": date.today().isoformat(),
        f"{args.command}_commit": commit_label(),
    }

    if args.command == "build":
        meta["order_seed"] = args.order_seed
    else:
        meta["runs_per_case"] = args.runs

    args.dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")


async def main(args: argparse.Namespace) -> None:
    settings = get_settings()
    embedder = CloudflareEmbedder.from_settings(settings)

    if embedder is None:
        raise SystemExit("Set CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN for precedents.")

    policy = load_policy()
    models = OpenAICompatibleModels(settings)
    cases = {case.id: case for case in load_cases()}
    seeds = await embed_seeds(embedder)
    count = settings.kangaroo_precedent_count
    memory = args.dir / MEMORY_PATH.name

    if args.command == "build":
        keys = load_reviewer_keys()
        seed_ids = [p.case_id for p, _ in seeds]
        pool = memory_pool(list(keys), golden_case_ids(), seed_ids, args.order_seed)
        await build_memory(
            models,
            policy,
            embedder,
            cases,
            pool,
            keys,
            seeds,
            path=memory,
            batch=args.concurrency,
            limit=args.limit,
            precedent_count=count,
        )
    else:
        await run_conditions(
            models,
            policy,
            embedder,
            cases,
            args.cases or golden_case_ids(),
            args.conditions,
            seeds,
            read_memory(memory),
            runs=args.runs,
            concurrency=args.concurrency,
            out=args.dir / RESULTS_PATH.name,
            rerun_outages=args.rerun_outages,
            precedent_count=count,
        )

    _write_meta(settings, models, args)


def cli() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--dir", type=Path, default=LEARNING_DIR, help="memory, results and run metadata"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    build = commands.add_parser(
        "build", parents=[common], help="decide and review pool cases into the memory"
    )
    build.add_argument("--limit", type=int, help="add at most this many cases this time")
    build.add_argument("--concurrency", type=int, default=2, help="cases per batch")
    build.add_argument("--order-seed", type=int, default=ORDER_SEED)

    test = commands.add_parser(
        "test", parents=[common], help="run the golden cases under memory conditions"
    )
    test.add_argument("--conditions", nargs="+", default=DEFAULT_CONDITIONS)
    test.add_argument("--cases", nargs="+", help="case IDs (default: every golden case)")
    test.add_argument("--runs", type=int, default=1)
    test.add_argument("--concurrency", type=int, default=2)
    test.add_argument("--rerun-outages", action="store_true", help="retry outage failures")

    args = parser.parse_args()

    try:
        for name in getattr(args, "conditions", []):
            parse_condition(name)
    except ValueError as error:
        parser.error(str(error))

    setup_logging(get_settings().kangaroo_log_level)
    asyncio.run(main(args))


if __name__ == "__main__":
    cli()
