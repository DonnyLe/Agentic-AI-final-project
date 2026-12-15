# Plan: Kangaroo approvals that come up DURING a Zoom meeting (ElevenLabs voice + card)

Status: v3. The ElevenLabs details were checked through the MCP, read-only, with no credits spent.
Zoom and Slack have no MCP here, so those API details stay marked (verify).

## Context
While a meeting is happening, Kangaroo notices an action ("let's file a ticket for the invoice bug"),
checks it against policy, and a prompt comes up in the meeting asking an eligible person to approve it,
by voice (ElevenLabs) or by clicking a card.

What the repo gives us:
- A `Case` = `segments` (`segment_id`, `speaker_id`, `speaker`, `text`) + `candidate_action` (a string)
  + `evidence` (roster, approvals, tickets; simulated) (app/src/kangaroo/models/case.py).
  Zoom's speaker-attributed transcript maps almost 1:1 onto `Segment`.
- Intake extracts `proposers`. `ReviewService.approve` refuses a proposer (review.py `_same_person`, by name).
  Policy names the approver per tier (guards.py `APPROVERS`). A live speaker name gives us this check for free.
- Approval is a separate call after the run (`POST /api/evaluations/{id}/reviewer-decision`),
  so the approval step adds nothing to run time. T1 notes and refusal logs auto-run with no prompt (`AUTOMATIC_OPERATIONS`).

What's missing (the real lift):
1. Live transcript in, as `Segment`s.
2. A candidate-action DETECTOR. Today `candidate_action` is pre-supplied by the corpus.
3. Live evidence: use a fixed roster and tickets fixture for the team.
4. Prompt out into the meeting, and the answer back, tied to an eligible person.
5. Run time: 35 to 216s per run on the free model (eval/report.md). Too slow to feel "live" without help.

## Verified on the ElevenLabs account (via MCP, read-only)
- **Free tier: 10,000 characters/month** of credits, 3 voice slots, 0 used. Concurrency limit 4 (burst 12).
- **No agents, no tools, no phone numbers** exist yet. So an outbound phone call is ruled out
  (it would need a Twilio or SIP number). Voice runs in the browser only.
- Workspace tool types: `webhook`, `client`, `api_integration_webhook`. So an agent can call our server (webhook tool)
  or the page (client tool).
- `agents_get_signed_url` exists: the backend mints a signed URL so the API key never reaches the browser.
- The MCP can create and configure the whole agent (`agents_generate` or `agents_create`, `agents_update_voice`,
  `agents_create_tool`, `agents_create_secret`, `agents_create_test` plus `agents_run_tests`). So agent setup is
  scripted from Claude rather than clicked together in the dashboard.
- Candidate voice: **Christian, Calm Conversational Agent** (`IDnQ7bZayM4vuzVVjGRe`, American, conversational). Check on the free tier
  that library voices work through the API, and that agent conversation minutes are enough for the demo (verify).
- Budget consequence: 10k characters is only about 50 prompts of 200 characters, rehearsal included.
  Keep spoken prompts short, cache rendered audio by text, and let rehearsal use the browser's built-in speech
  (a `VOICE=browser|elevenlabs` switch). Use ElevenLabs only for the real demo. Upgrade a tier if more is needed.

## Design
Meeting source (swappable) -> segment buffer -> detector -> create case + `RunService.start` -> run
-> pending approval -> **in-meeting prompt** (card plus voice) -> approve or reject -> `ReviewService`.

- `TranscriptSource` interface (new `kangaroo/live/`), two adapters:
  - `ReplaySource`: replays a corpus meeting (data/corpus.jsonl) on a timer. Deterministic, no external deps.
  - `ZoomSource`: real Zoom, later (options below).
- **Detector** (new `Role.DETECTOR` in config.py, a small structured-output call like intake.py): every N segments or
  on a pause, return zero or more `{candidate_action, segment window}`. Dedupe per meeting. Build a `Case` with the
  roster/evidence fixture and persist it (api/routes/cases.py, db/repository).
- **Making it feel live**: use a faster model per role (the `kangaroo_model_*` envs already exist), set `max_rounds` to 1 in `build_graph`,
  queue prompts and deliver them at the next pause, and frame them as "Earlier, Tom proposed filing a ticket for the invoice PDF bug."
  Show a "Kangaroo is checking policy..." card at once and speak only when the verdict lands.
- **Prompt and answer (revised after checking ElevenLabs)**: the voice is a 1:1 **ElevenLabs Agent running in the eligible
  approver's browser tab**, not a bot listening to the whole room. When a prompt is ready, the page starts a session with a signed URL
  from `POST /api/voice/session` and dynamic variables (summary, action, proposer). The agent speaks the request,
  takes a spoken "approve" or "reject because...", reads it back, and on "yes" calls a **webhook tool** `submit_decision` on our server.
  That tool calls `ReviewService.approve/reject` with the approver's name. Why: it avoids multi-speaker turn-taking trouble and
  our own speech-to-text, and it uses the ElevenLabs Agents features directly. In a Zoom demo the approver's tab audio is
  shared into the call, so everyone hears it.
- **Card**: the same prompt as Approve and Reject buttons on the meeting-room page (reuses the existing review endpoint). It's the fallback when audio is noisy or credits run out.
- **Safety**: the session token binds a voice session to ONE evaluation and ONE approver name; the model can't pick another run.
  The server still refuses a proposer and validates reject outcomes (`outcome_problems`). The agent must read back and get an explicit "yes".
- **Slack** stays a low-priority fallback (Block Kit buttons call the same service).

## Zoom ingress options
| Option | Lift | Gives | Gaps / risk |
|---|---|---|---|
| D. Replay-first: meeting-room page replays a corpus meeting; prompt appears in it; screen-share it in a real Zoom with "Share computer sound" | ~1 to 1.5 days | A real prompt mid-"meeting", deterministic | Transcript isn't live Zoom speech |
| A. Hosted meeting-bot API (Recall.ai-style) joins real Zoom | +1.5 to 2 days (verify) | Live speaker-attributed transcript | Third-party account and cost; bot is a visible participant |
| B. Zoom RTMS + Zoom App | +2 to 3 days (verify) | No bot; in-client sidebar card | No audio back into the meeting |
| C. Own Meeting SDK bot | 4 to 5+ days | Full control | Not worth it |
Chosen: D first, then A if time allows. The voice agent runs in the approver's browser either way, so the Zoom adapter only has to supply transcript.

## Lift summary
| Piece | Lift |
|---|---|
| Foundation: notify hook in `RunService._finish`, public routes outside `require_token` (app.py), settings, keep Render warm (free tier sleeps after 15 min) | ~0.5 day |
| Detector + live case builder + segment buffer | ~1 day |
| Replay source + meeting-room UI + prompt card | ~1 to 1.5 days |
| ElevenLabs agent (set up via MCP) + `/api/voice/session` + `submit_decision` webhook tool + `@elevenlabs/react` hook (verify package) | ~1 to 1.5 days |
| Real Zoom adapter (A) | ~1.5 to 2 days |
| Slack buttons (fallback) | ~0.5 to 1 day |
Total for the recommended demo path (D plus voice): about 4 to 5 days. Add 1.5 to 2 for real Zoom.

## Build order
1. Foundation. 2. `TranscriptSource` + `ReplaySource` + detector + live case builder.
3. Meeting-room UI with the prompt card. 4. ElevenLabs agent, session endpoint, webhook tool, voice in the UI.
5. Real Zoom (A), then Slack, if time allows.

## Critical files
- app/src/kangaroo/ai/agents/runner.py (`_finish` hook), app.py (`production_services`, public routers), config.py (settings, `Role.DETECTOR`)
- review.py (reuse `ReviewService`), api/routes/runs.py (reuse the review endpoint), api/routes/cases.py (live cases)
- models/case.py (`Case`, `Segment`), ai/agents/intake.py (pattern for the detector), ai/agents/graph.py (`max_rounds`)
- frontend/src/components/Review.tsx, api.ts, screens/RunScreen.tsx (meeting-room UI)
- tests: app/tests/test_api.py, tests/fakes.py; respx for HTTP mocks

## Verification
- Unit: detector dedupe; session token bound to one evaluation (wrong id refused); proposer can't approve; reject with a bad outcome refused;
  webhook tool rejects a missing or wrong secret; notify failure doesn't fail a run.
- ElevenLabs agent: `agents_create_test` plus `agents_run_tests` (read-back required, no tool call without "yes").
- Replay E2E: replay a corpus meeting with a T2 action. Confirm the detector fires, the run completes, the prompt appears at the next pause,
  a spoken or clicked approval writes an `ActionRecord`, and the proposer's attempt is refused.
- Latency: time segment -> prompt with the fast model, and record it. Count characters spent on the ElevenLabs account via `account_get_usage` before and after a rehearsal.
- Don't re-run the full eval; the graph is unchanged.

## Still open
- Demo date (it decides whether real Zoom is realistic).
- Verify the (verify) items: Zoom and Slack APIs, `@elevenlabs/react`, free-tier library-voice and agent-minute limits.
