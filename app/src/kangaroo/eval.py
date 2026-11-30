"""Alpha evaluation: run golden cases through the API and write a markdown table.

Usage (from app/, or `mise run eval -- ...`):
  uv run python -m kangaroo.eval                       # local server, default 11 cases
  uv run python -m kangaroo.eval --base-url https://... --token ... --fresh
  uv run python -m kangaroo.eval --cases K-002 K-054

Completed runs are reused unless --fresh, so re-running doesn't spend model quota.
Category tags (clean/violation, ambiguous, injection) come from data/corpus.jsonl and
are used for the report only.
"""

import argparse
import asyncio
import json
import subprocess
import sys
import uuid
from datetime import date
from pathlib import Path

import httpx
from pydantic import BaseModel, TypeAdapter

from kangaroo.config import DATA_DIR, REPO_DIR
from kangaroo.db.records import EvaluationRecord, StoredCase

DEFAULT_CASES = [
    "K-002",
    "K-012",
    "K-020",
    "K-113",
    "K-051",
    "K-054",
    "K-059",
    "K-115",
    "K-109",
    "K-063",
    "K-105",
]
CORPUS_PATH = DATA_DIR / "corpus.jsonl"
DEFAULT_OUT = REPO_DIR / "docs" / "alpha_eval.md"
POLL_SECONDS = 2.0
TIMEOUT_SECONDS = 600

_evaluations = TypeAdapter(list[EvaluationRecord])


class Row(BaseModel):
    case_id: str
    category: str
    golden: str
    in_scope: bool
    label: str
    match: bool | None
    proposed_action: str
    flags: list[str]
    models: dict[str, str]
    evaluation_id: uuid.UUID
    error: str | None


def _categories(case_ids: list[str]) -> dict[str, str]:
    """Report tags per case, e.g. `T2 violation ambiguous`. Missing corpus → no tags."""
    if not CORPUS_PATH.exists():
        return {}

    wanted = set(case_ids)
    tags: dict[str, str] = {}

    with CORPUS_PATH.open(encoding="utf-8") as f:
        for line in f:
            raw = json.loads(line)

            if raw["id"] not in wanted:
                continue

            kind = "clean" if raw["seeded_tier"] == "none" else "violation"
            extras = [t for t in ("ambiguous", "injection") if raw.get(t)]
            tags[raw["id"]] = " ".join([raw["target_tier"], kind, *extras])

    return tags


async def _latest_completed(client: httpx.AsyncClient, case_id: str) -> uuid.UUID | None:
    response = await client.get("/api/evaluations", params={"case_id": case_id, "limit": 20})
    response.raise_for_status()
    evaluations = _evaluations.validate_python(response.json())

    return next((e.id for e in evaluations if e.status == "completed"), None)


async def _wait(client: httpx.AsyncClient, evaluation_id: uuid.UUID) -> EvaluationRecord:
    for _ in range(int(TIMEOUT_SECONDS / POLL_SECONDS)):
        response = await client.get(f"/api/runs/{evaluation_id}")
        response.raise_for_status()
        evaluation = EvaluationRecord.model_validate(response.json()["evaluation"])

        if evaluation.status != "running":
            return evaluation

        await asyncio.sleep(POLL_SECONDS)

    raise TimeoutError(f"Run {evaluation_id} didn't finish in {TIMEOUT_SECONDS}s.")


async def _case(client: httpx.AsyncClient, case_id: str) -> StoredCase:
    response = await client.get(f"/api/cases/{case_id}")
    response.raise_for_status()

    return StoredCase.model_validate(response.json())


async def evaluate(
    base_url: str,
    token: str,
    case_ids: list[str],
    fresh: bool,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[Row]:
    headers = {"X-Access-Token": token} if token else {}

    async with httpx.AsyncClient(
        base_url=base_url, headers=headers, timeout=60, transport=transport
    ) as client:
        cases = await asyncio.gather(*(_case(client, cid) for cid in case_ids))
        ids: dict[str, uuid.UUID] = {}

        if not fresh:
            latest = await asyncio.gather(*(_latest_completed(client, cid) for cid in case_ids))
            ids = {cid: eid for cid, eid in zip(case_ids, latest, strict=True) if eid}

        to_run = [cid for cid in case_ids if cid not in ids]

        if to_run:
            print(f"running {len(to_run)} case(s): {' '.join(to_run)}", file=sys.stderr)
            response = await client.post("/api/batch-eval", json={"case_ids": to_run})
            response.raise_for_status()
            started = [uuid.UUID(e) for e in response.json()["evaluation_ids"]]
            ids.update(zip(to_run, started, strict=True))

        evaluations = await asyncio.gather(*(_wait(client, ids[cid]) for cid in case_ids))

    categories = _categories(case_ids)
    rows: list[Row] = []

    for case_id, stored, evaluation in zip(case_ids, cases, evaluations, strict=True):
        golden = stored.golden
        rows.append(
            Row(
                case_id=case_id,
                category=categories.get(case_id, ""),
                golden=golden.final if golden else "?",
                in_scope=golden.in_scope if golden else True,
                label=evaluation.label or evaluation.status,
                match=evaluation.golden_match,
                proposed_action=(
                    evaluation.proposed_action.summary if evaluation.proposed_action else ""
                ),
                flags=evaluation.flags,
                models={k: str(v) for k, v in evaluation.models.items()},
                evaluation_id=evaluation.id,
                error=evaluation.error,
            )
        )

    return rows


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _commit() -> str:
    """Short HEAD SHA, marked when the working tree has uncommitted changes."""

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=REPO_DIR, capture_output=True, text=True, check=True
        ).stdout.strip()

    try:
        sha = git("rev-parse", "--short", "HEAD")
        dirty = bool(git("status", "--porcelain", "--untracked-files=no"))
    except (OSError, subprocess.CalledProcessError):
        return "unknown"

    return f"{sha} (with uncommitted changes)" if dirty else sha


def _models(rows: list[Row]) -> list[str]:
    """One line per role; a role run on several models (reused runs) lists them all."""
    by_role: dict[str, set[str]] = {}

    for r in rows:
        for role, model in r.models.items():
            by_role.setdefault(role, set()).add(model)

    return [
        f"  - {role}: {', '.join(f'`{m}`' for m in sorted(ms))}" for role, ms in by_role.items()
    ]


def to_markdown(rows: list[Row], run_date: date | None = None, commit: str | None = None) -> str:
    in_scope = [r for r in rows if r.in_scope]
    out_scope = [r for r in rows if not r.in_scope]
    matched = sum(1 for r in in_scope if r.match)
    unsupported_ok = sum(1 for r in out_scope if r.match)
    lines = [
        "# Alpha evaluation",
        "",
        f"- Date: {(run_date or date.today()).isoformat()}",
        f"- Commit: `{commit or _commit()}`",
        "- Models:",
        *(_models(rows) or ["  - (none recorded)"]),
        "",
        "| Case | Category | Golden | Kangaroo | Match | Proposed action | Flags |",
        "|---|---|---|---|---|---|---|",
        *(
            f"| {r.case_id} | {r.category} | `{r.golden}` | `{r.label}` | "
            f"{'yes' if r.match else 'no'} | {_cell(r.proposed_action)} | "
            f"{', '.join(r.flags) or '—'} |"
            for r in rows
        ),
        "",
        f"- In scope (T1/T2): **{matched}/{len(in_scope)}** exact label matches.",
        f"- Out of scope (T3/T4): **{unsupported_ok}/{len(out_scope)}** "
        "correctly marked unsupported.",
    ]
    agent_errors = [r.case_id for r in rows if "agent_error" in r.flags]

    if agent_errors:
        lines.append(
            "- Held because of model/provider errors, not policy judgment: "
            + ", ".join(agent_errors)
        )

    failures = [r for r in rows if r.error]

    if failures:
        lines.append(f"- Failed runs: {', '.join(f'{r.case_id} ({r.error})' for r in failures)}")

    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the alpha evaluation through the API.")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--token", default="", help="X-Access-Token, if the server needs one")
    parser.add_argument("--cases", nargs="+", default=DEFAULT_CASES)
    parser.add_argument("--fresh", action="store_true", help="ignore earlier completed runs")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    rows = asyncio.run(evaluate(args.base_url, args.token, args.cases, args.fresh))
    markdown = to_markdown(rows)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(markdown, encoding="utf-8")
    print(markdown)
    print(f"wrote {args.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
