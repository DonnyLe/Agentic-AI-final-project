# Kangaroo

Policy-governed meeting action agent (CS4973 final project). A reviewer works through a
queue of meeting cases. Each case runs through a LangGraph multi-agent workflow (intake,
precedent search, supervisor, evidence, adjudicator, code guards, action agent), and the
reviewer gets a decision with the broken policy rules, the evidence and its sources, the
past decisions the adjudicator saw, and a proposed action. Approving runs the action in
Kangaroo's simulated team systems. Rejecting records the correct outcome and a reason,
and later similar cases retrieve that decision.

- `app/`: Python backend (FastAPI, LangGraph, SQLAlchemy + Alembic, Postgres + pgvector)
- `frontend/`: React reviewer UI (Vite, Tailwind)
- `data/`: policy, corpus, golden labels and seed precedents
- `eval/`: saved evaluation results and the scored report
- `docs/`: reports and plans

## How a case flows

1. **Intake** (LLM) classifies the candidate action's tier (T1-T4) and its proposers.
2. **Precedent search** (code) embeds a short case description (Cloudflare Workers AI, or a
   local Ollama model) and finds the most similar past decisions in Postgres (pgvector cosine distance).
3. **Supervisor** (LLM) picks evidence tasks, adjudicates, or escalates. At most two
   evidence rounds.
4. **Evidence agent** (LLM + 8 read-only tools) gathers findings with sources.
5. **Adjudicator** (LLM) rules on the case with the findings and past decisions. **Guards**
   (code) check the rules and pick the operation from a fixed ladder.
6. **Action agent** (LLM, no tools) drafts the note, ticket, hold, PR or plan.
7. The runner saves the decision as a precedent. T1 notes and refusal logs run at once;
   everything else waits in the review queue. Only code calls the write tool
   (`perform_action`): automatically for those two, otherwise after a reviewer approves.

A proposer can't approve their own action. A reviewer who rejects picks the correct
outcome (`none` or a tier and its rules) and gives a reason; the original action doesn't
run, and the saved precedent is updated so later cases see the correction.

## Prerequisites

- Python 3.13 and [uv](https://docs.astral.sh/uv/) 0.12+
- [Bun](https://bun.sh/) 1.4+ and Node 22.18+
- Docker (for the local Postgres)
- An [OpenRouter](https://openrouter.ai/keys) API key (free models work)
- For precedent embeddings, either a Cloudflare account ID and an API token with Workers AI
  access, or a local [Ollama](https://ollama.com) with `nomic-embed-text` pulled (see below)

## Setup

```bash
# Local Postgres on localhost:5432
docker compose up -d

# Backend
cd app
cp .env.example .env        # fill in OPENROUTER_API_KEY and CLOUDFLARE_* (or the Ollama option below); DATABASE_URL points at local Postgres
uv sync
uv run alembic upgrade head
uv run python -m kangaroo.seed   # corpus, golden labels, seed precedents

# Frontend
cd ../frontend
bun install
```

### Embedding with Ollama instead of Cloudflare

To run precedent search without a Cloudflare account, pull an embedding model and select it
in `app/.env`, then re-seed:

```bash
ollama pull nomic-embed-text
# app/.env
KANGAROO_EMBEDDER=ollama                          # embeds via LLM_BASE_URL/embeddings
KANGAROO_OLLAMA_EMBEDDING_MODEL=nomic-embed-text  # default; must return 768 dimensions
```

Use one embedding model per database: vectors from different models aren't comparable, so
re-seed after switching and keep the deployed (Neon) database on Cloudflare.

## Run locally

```bash
# Terminal 1: API on :8000
cd app && uv run uvicorn kangaroo.app:app --port 8000 --reload

# Terminal 2: UI on :5173 (proxies /api to :8000)
cd frontend && bun run dev
```

Open the UI, pick a case, and press **Run case**. Runs that need a reviewer show up under
**Review queue**.

## Environments

Local dev reads `app/.env` (local Postgres). The deployed Neon database lives in
`app/.env.prod`, which is only read when `KANGAROO_ENV=prod` is set. Both files are
gitignored.

```bash
KANGAROO_ENV=prod uv run alembic upgrade head      # migrate Neon
```

## Evaluation

The eval runs Kangaroo and a one-call baseline (full policy and full case, no tools, no
other agents, no past decisions, same model as the adjudicator) three times on every case
in `data/golden.csv`. It calls the agents directly and never touches the app database:
each run searches an in-memory store loaded with `data/precedents_seed.jsonl`, and
nothing a run decides is saved back.

```bash
cd app
uv run python -m kangaroo.evaluation.run      # writes eval/results.csv and eval/run_meta.json
uv run python -m kangaroo.evaluation.score    # writes eval/report.md (Tables 1 and 2, mismatches)
```

The run script only reads the case IDs from `golden.csv` and only `id` and `content`
from the corpus. It skips rows already saved, so an interrupted run resumes;
`--rerun-outages` retries runs that failed because of rate limits or provider errors.
The scoring script is the only code that reads the labels.

## Tests and checks

```bash
cd app && uv run pytest && uv run ruff check && uv run ruff format --check
cd frontend && bun run check
```

## mise tasks

`mise.toml` wraps the commands above. Run `mise tasks` for the full list.

```bash
mise install                  # uv, bun and node at the pinned versions
mise run install              # uv sync + bun install
mise run db:up                # local Postgres
mise run db:dev:migrate:up    # alembic upgrade head
mise run db:dev:seed          # corpus, golden labels, seed precedents
mise run dev                  # API on :8000 and UI on :5173
mise run eval                 # run the evaluation, then score it
mise run check                # what CI runs: lint, format check, typecheck, tests
mise run fix                  # lint autofixes + format
```

`db:dev:*` tasks use the local database (`app/.env`). `db:prod:*` tasks use Neon (they
set `KANGAROO_ENV=prod`, so they read `app/.env.prod`):

```bash
mise run db:prod:migrate:status   # current revision, latest revision, model drift check
mise run db:prod:migrate:up       # alembic upgrade head
```

## Deploy (Render)

`render.yaml` is a Render blueprint for one Docker web service built from
`Dockerfile`. Bun builds the SPA, and FastAPI serves it together with `/api`.
Migrations also run on container start, so a deploy never boots against an old schema.

1. Push the branch, then in Render choose **New > Blueprint** and pick this repo.
2. When prompted, enter `OPENROUTER_API_KEY`, `DATABASE_URL` (the Neon URL from
   `app/.env.prod`) and optionally `KANGAROO_ACCESS_TOKEN`. With a token set, the UI
   asks for it once and keeps it in the browser.
3. Before the first deploy, run `mise run db:prod:migrate:status` and, if needed,
   `db:prod:migrate:up`, then `mise run db:prod:seed` to load the seed precedents.
   Also set `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` on the service. The deployed
   service embeds with Cloudflare (`KANGAROO_EMBEDDER=cloudflare` in `render.yaml`).

The free plan sleeps after 15 minutes idle, so the first request after that is slow.
