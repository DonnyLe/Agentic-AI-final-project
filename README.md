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

1. **Intake** (LLM) classifies the candidate action's tier (T1-T4), its proposers, and
   the decisive facts of the meeting (objections, owners, approvals; no verdict).
2. **Precedent search** (code) embeds a short case description, decisive facts included,
   with Cloudflare Workers AI and finds the most similar past decisions in Postgres
   (pgvector cosine distance). It searches only the requesting user's precedents and the
   shared seed ones, and skips precedents for the case itself (and, in a meeting, for the
   stored case the meeting replays).
3. **Supervisor** (LLM) picks evidence tasks, adjudicates, or escalates. At most two
   evidence rounds.
4. **Evidence agent** (LLM + 8 read-only tools) gathers findings with sources.
5. **Adjudicator** (LLM) rules on the case with the findings and past decisions. **Guards**
   (code) check the rules and pick the operation from a fixed ladder.
6. **Action agent** (LLM, no tools) drafts the note, ticket, hold, PR or plan.
7. The runner saves the decision as a precedent. T1 notes and refusal logs run at once;
   everything else waits in the review queue. Only code calls the write tool
   (`perform_action`): automatically for those two, otherwise after a reviewer approves.
8. A filed ticket goes to the **fixer agent** (see [Ticket fixes](#ticket-fixes)), which
   opens a draft PR on the configured repository when the ticket is clear enough.

A proposer can't approve their own action. A reviewer who rejects picks the correct
outcome (`none` or a tier and its rules) and gives a reason; the original action doesn't
run, and the saved precedent is updated so later cases see the correction.

Each user has their own precedent memory. API calls that start runs or meetings, and
`GET /api/precedents`, read the user from the `X-User-Id` header (`default` when it's
absent; the frontend sends the `kangaroo.userId` value from localStorage). The header is
not authentication: it keeps users' past decisions apart, but anyone with the access
token can name any user.

## Prerequisites

- Python 3.13 and [uv](https://docs.astral.sh/uv/) 0.12+
- [Bun](https://bun.sh/) 1.4+ and Node 22.18+
- Docker (for the local Postgres)
- An LLM API key: [OpenRouter](https://openrouter.ai/keys) (free models work), [xAI Grok](https://console.x.ai/) (`XAI_API_KEY` or `GROK_API_KEY`), or OpenAI — the app detects which is set
- A Cloudflare account ID and an API token with Workers AI access (precedent embeddings)

## Setup

```bash
# Local Postgres on localhost:5432
docker compose up -d

# Backend
cd app
cp .env.example .env        # fill in an LLM key (OPENROUTER_API_KEY, XAI_API_KEY, or OPENAI_API_KEY) and CLOUDFLARE_*; DATABASE_URL points at local Postgres
uv sync
uv run alembic upgrade head
uv run python -m kangaroo.seed   # corpus, golden labels, seed precedents

# Frontend
cd ../frontend
bun install
```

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

### Learning from reviewer corrections

A second experiment asks whether Kangaroo gets better as reviewers correct it, and
whether its own unreviewed decisions help or hurt.

1. **Build a memory** (`learning build`). Kangaroo decides the 73 pool cases (corpus
   cases that are neither golden cases nor seed precedents) in a fixed shuffled order,
   each one searching the memory built so far. A simulated reviewer approves a decision
   that matches the case's seeded label and otherwise corrects it to that label, with the
   case's generation note as the reason. The seeded labels match the final labels on all
   39 golden cases. Each entry keeps the agent's decision and the reviewed one.
2. **Test** (`learning test`). The golden cases run under memory conditions: `none` (no
   past decisions), `seed` (the 10 seed precedents, Kangaroo's default), `reviewed:K`
   (seed plus the first K reviewed pool decisions) and `agent:K` (the same K decisions,
   unreviewed). K is a number or `all`. Golden cases never enter the memory.
3. **Score** (`learning_score`). Accuracy for each condition with a learning-curve chart, a
   paired sign test against `seed`, what precedent search retrieved, how often a run
   copied a wrong nearest decision, and Kangaroo's own accuracy on the pool while the
   memory grew.

```bash
cd app
uv run python -m kangaroo.evaluation.learning build            # eval/learning/memory.jsonl
uv run python -m kangaroo.evaluation.learning test \
  --conditions none seed reviewed:25 reviewed:50 reviewed:all agent:all
uv run python -m kangaroo.evaluation.learning_score            # eval/learning/report.md
```

Both commands resume: `build` skips cases already in the memory, and `test` skips saved
rows (`--rerun-outages` retries outage failures). `build --limit N` adds at most N cases
per call, which helps with daily free-model quotas. Each Kangaroo run makes several model
calls, so one condition costs 39 runs per `--runs`. Rows saved under `reviewed:all` before
the memory grew are kept, and `test` warns about them; delete them to rerun.
`--dir` writes everything somewhere other than `eval/learning/`.

## Meeting room and voice approvals

The **Meeting room** screen replays a recorded meeting line by line, or runs a live one. Kangaroo
detects actions people propose (`KANGAROO_MODEL_DETECTOR`), runs each through the usual graph,
and asks the right person to approve with the same card as the review queue, or by voice.

A live meeting runs on one shared laptop: each person has a push-to-talk button (or holds their
number key), and what they say while holding it is credited to them. It starts from a **blank
board** by default: no tickets, and the team is whoever has spoken. Tickets approved during the
meeting land on the board (`GET /api/meetings/{id}/board`), so a later proposal sees them as
possible duplicates. Pick a stored case instead to borrow its roster and tickets.

Each person at the laptop picks a role (and optionally a component they own), and the blank
board's roster comes from those. The meeting room then names who may decide each prompt by the
policy's tier table, in code, with no extra model calls: an engineer for a ticket (T2), a
required attendee for a hold (T3), the component's owner for a code change (T4), never a
proposer. Card decisions go through `POST /api/meetings/{id}/runs/{run}/decision`, which refuses
anyone else; voice sessions only include eligible people.

With **Ask out loud at pauses** on, Kangaroo waits until nobody has held a talk button for 3
seconds, then starts the voice call itself and puts the prompt to everyone at the laptop who may
decide it, one prompt at a time. Whoever answers holds their name button during the call (it
doesn't transcribe then), so nobody has to say their name.

Voice runs an ElevenLabs agent in the approver's browser. Set `ELEVENLABS_API_KEY` (read access
to ElevenAgents is enough) and `ELEVENLABS_AGENT_ID`; without both the voice button is off and
the card still works. The agent records a decision with its `record_decision` **client tool**
(`decision`: approve or reject, `reason`), which runs in the meeting page: the page records it
through the meeting decision endpoint under whoever held their name button (or the only eligible
person), and tells the agent whether it was recorded. Nothing calls back into the server from
ElevenLabs, so this works locally too. The agent needs the dynamic variables `approver_name`,
`proposer`, `action` and `summary`, which `POST /api/voice/session` returns.

## Google Calendar holds

With `KANGAROO_CALENDAR=google`, a hold approved in a **live, blank-board** meeting becomes a
real tentative event on the meeting host's Google Calendar. Replays, stored cases and the eval
stay simulated, because their attendees are fictional.

- **One account, the host's.** The host presses **Connect** on the meeting room's setup screen
  and signs in with Google once. The refresh token is stored encrypted with `KANGAROO_SECRET_KEY`.
  Kangaroo asks only for `calendar.events.owned` (create events on the host's own calendars) and
  `calendar.events.freebusy` (busy/free of calendars shared with the host), plus `openid email`.
- **Attendees by email.** Add each person's email next to their role. A hold invites those
  addresses; a person without one can't be on a real hold (the approval says so).
- **Busy/free only.** During the run, the evidence agent's `check_availability` asks Google for
  the attendees' busy blocks on that day, never event titles. A calendar the host can't see comes
  back as *unknown*, not free. Working hours default to 09:00-17:00 in the host's time zone.
- **Approval creates it.** Approving checks R3.1 and R3.3 in code (attendees on the roster with
  emails, at most 60 minutes, in the future), checks busy/free again (R3.2), then creates a
  `tentative` event with `sendUpdates=none`. The card links to the event. If someone became
  busy in the meantime, nothing is created and the run stays pending.

Setup, once: create a Google Cloud project; turn on the Google Calendar API; set up the OAuth
consent screen as External, in Testing, with each teammate added as a test user (Google shows an
"unverified app" warning in testing; that's expected); create an OAuth client of type Web
application with the redirect URI `http://localhost:5173/api/google/callback` (and the deployed
URL's `/api/google/callback`); then fill in the `GOOGLE_*` settings and `KANGAROO_SECRET_KEY` in
`app/.env` and run `uv run alembic upgrade head`.
## Ticket fixes

When a ticket is filed (an approved `file_ticket`, from the review queue or a meeting), a
fixer agent can pick it up, fix it in a sandbox and open a **draft PR**. The ticket shows
its status on the meeting board and in the run's results, and updates while the agent works:
`queued → triaging → starting_sandbox → cloning → investigating → testing → opening_pr →
pr_opened`, or it stops at `needs_info`, `skipped` or `failed` with the reason.

1. **Repository.** Install Kangaroo's GitHub App on the repo (see below). Then click your
   name at the bottom of the sidebar and set **Repository for ticket fixes**: `owner/name`
   or its GitHub URL, and optionally a base branch. The field suggests the repos the app is
   installed on, and it's one setting shared by everyone. Before saving, the server checks
   the app is installed there and may push branches and open PRs.
2. **Clarity check.** Tickets the action agent marked "needs info" (R2.1) stop right away.
   Otherwise one model call (`KANGAROO_MODEL_FIXER`) decides whether the goal of the change
   is reasonably clear. "Totals round down instead of to the nearest cent" goes ahead, while
   "checkout is broken" stops at `needs_info` with a question for the reporter, and no
   sandbox starts. **Run anyway** (or **Try again** after a failure) skips the check.
3. **Sandbox.** A Daytona sandbox (or Docker with `KANGAROO_SANDBOX=docker`), set up like the
   course's DADA3 sandboxes but with a network, so it can clone and install dependencies. A
   Daytona sandbox may only reach `KANGAROO_SANDBOX_DOMAINS` (GitHub and the package
   registries by default). Daytona Tier 1 and 2 plans lock the network and refuse that list,
   so Kangaroo creates the sandbox without it; those plans still reach GitHub and the package
   registries. It is deleted when the job ends, even if the job fails, and a
   time limit backs that up.
4. **Fixer.** A deepagents deep agent whose backend is the sandbox: its file tools and
   `execute` run only in there. It reproduces the problem, makes a small change, adds a
   test and ends with `submit_fix` (a summary and a test command) or `give_up`.
5. **Draft PR.** The server reruns the agent's test command on the final tree. It then
   commits the changed files through GitHub's API on a `kangaroo/tck-<id>-fix-<job>` branch
   and opens a draft PR. The PR body has the summary, the ticket, and the test command with
   its output; failing tests are disclosed (R4.4). Kangaroo never merges.

### Demo: a replayed meeting that gets a bug fixed

[`data/demos/cart-rounding-meeting.json`](data/demos/cart-rounding-meeting.json) is a recorded
bug triage about [kangaroo-fix-test](https://github.com/josh-torre/kangaroo-fix-test), whose
`cart.total()` truncates to the cent instead of rounding (a $0.29 item totals $0.28). It is
not in the corpus, so the evaluation numbers don't change. To load it as a custom case:

```bash
curl -X POST localhost:8000/api/cases -H 'Content-Type: application/json' \
  -H "X-Access-Token: $KANGAROO_ACCESS_TOKEN" -d @data/demos/cart-rounding-meeting.json
```

1. Set **Repository for ticket fixes** to `josh-torre/kangaroo-fix-test`.
2. In the **Meeting room**, choose **Replay a recording** and pick the new `C-…` case
   (`bug triage · File a defect ticket: Component: checkout…`).
3. Kangaroo catches Maya's request to file the ticket and checks it as T2. Approve it as
   **Priya Nair** or **Marcus Bell** (Maya proposed it, so she can't approve it).
4. The ticket clears triage, since it gives expected and actual behavior and a repro. The
   fixer then opens a draft PR that rounds `total()` to the nearest cent and adds a test.

### GitHub access: a GitHub App, no personal token

Kangaroo uses its own GitHub App rather than a person's token. The server holds only the
app's ID and private key. For each step it asks GitHub for an **installation token** that
lasts one hour, covers only the configured repo, and has only the permissions that step
needs:

- **Clone:** `contents: read`. This token only enters the sandbox inside the one clone
  command, sent as an HTTP header, so it's never written to disk. It can't push anything.
- **Push and PR:** `contents: write` and `pull_requests: write`. This token is requested
  after the sandbox is deleted and only used from the server, through GitHub's API. Nothing
  the agent left in the sandbox (a git hook, a changed remote) ever sees it.

The app can only reach repos where someone installed it, and uninstalling it cuts off
access at once. PRs show up as `<app-name>[bot]`.

**Set up the app once:**

1. On GitHub, go to **Settings → Developer settings → GitHub Apps → New GitHub App** (under
   an organization's settings if the repos belong to one). Give it a name, which also sets
   the URL name ("slug") in `github.com/apps/<slug>`, and any homepage URL.
2. Under **Webhook**, untick **Active**: Kangaroo doesn't listen for events.
3. Under **Repository permissions**, set **Contents: Read and write** and **Pull requests:
   Read and write**. Metadata becomes read-only on its own. Leave everything else at No
   access.
4. Create the app. Note its **App ID**, then under **Private keys** choose **Generate a
   private key**, which downloads a `.pem` file.
5. Choose **Install App**, then install it on the repos tickets should be fixed in ("Only
   select repositories" is the safer choice).
6. Set `GITHUB_APP_ID` and either `GITHUB_APP_PRIVATE_KEY_FILE` (the path to the `.pem`,
   e.g. a Render secret file at `/etc/secrets/github-app.pem`) or `GITHUB_APP_PRIVATE_KEY`
   (its contents; `\n` escapes are fine on one line). `GITHUB_APP_SLUG` is optional and
   adds an "Install on GitHub" link to the profile panel.

Keep the `.pem` out of the repo. To rotate it, generate a new key on the app's page, deploy
it, then delete the old one.

Also set `DAYTONA_API_KEY`. Without these settings, filed tickets show `skipped` with what's
missing.
Each fix makes many model calls and shares the per-minute rate limit with case runs. Pick a
strong coding model for `KANGAROO_MODEL_FIXER`: small free models often give up or run out
of steps. One job runs at a time (`KANGAROO_MAX_CONCURRENT_FIXES`), for at most
`KANGAROO_FIX_TIMEOUT_MINUTES`. A job that a server restart interrupts is marked `failed`.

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
mise run eval:learning        # build the memory, test the default conditions, score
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
   Also set `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` on the service.

The free plan sleeps after 15 minutes idle, so the first request after that is slow.
