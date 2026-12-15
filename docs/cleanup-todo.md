# Cleanup TODO

Branch: `fp4-meeting-approvals-plan` (PR #8). The cleanup pass is in the working tree and **not committed**.

## Done in the cleanup pass

- **ElevenLabs webhook path removed.**
  - Removed: `/api/voice/decision`, session tokens, the webhook secret and token-lifetime settings, and their schemas, tests, `.env.example`/`render.yaml` entries and README text.
  - Voice now needs only `ELEVENLABS_API_KEY` and `ELEVENLABS_AGENT_ID`.
- **Frontend split into one component per file.**
  - Each screen has a folder under `screens/<name>/`, with its private components in `screens/<name>/components/`.
  - Shared components are in `components/`, with `components/review/` and `components/sidebar/` for the larger groups.
  - `api/`, `hooks/` and `lib/` are separate modules.
  - `MeetingScreen` is down from 1014 lines to 121, `RunScreen` from 456 to 94.
- **Backend:** shortened every function the list named, removed the duplication it listed, and cut the comment slop.
- **Data scripts:** same treatment. Outputs are byte-identical before and after.
- **Checks:**
  - Backend: 136 passed, 8 skipped (the webhook tests are gone); `ruff check` and `ruff format` clean.
  - Frontend: `bun run check` and `bun run build` pass.

## Bugs, left as they were on purpose

- [ ] `live/meetings.py` `_start`: evicting a meeting past 50 leaves its task running. A live meeting then waits forever and its SSE stream never ends.
- [ ] `live/meetings.py` `start_live`: `_people[meeting_id]` is set before the case lookup that can fail, so a failed start leaks an entry.
- [ ] `voice.py` `spoken_variables` has two docstrings.
- [ ] `hooks/usePushToTalk.ts`: unmount calls `stop()`, not `abort()`, so a last line can still be sent after you leave.
- [ ] `screens/meeting/people.ts`: `localStorage` calls have no try/catch. Use `lib/storage.ts`.
- [ ] `screens/meeting/useTalkKeys.ts`: keyup releases push-to-talk even while you're typing.
- [ ] `MeetingScreen` `leave`: doesn't reset `autoTarget`.
- [ ] `VoiceControls`: the `.then(() => undefined, () => autoDone())` reject handler can never run.
- [ ] `MeetingScreen`: the `RoomContext` value is a new object every render.
- [ ] `KangarooFeed`: notices are keyed by their message text.
- [ ] Custom case IDs can collide between `POST /api/cases` and meeting detection, and the upsert silently overwrites.

## Skipped because they change API or behavior

- [ ] Return `204` instead of `Health(ok=True)` from `set_participants` and `end_meeting`.
- [ ] Send one SSE event type for meetings with `kind` in the data, which removes `MEETING_EVENTS` on the frontend.
- [ ] Have `/approvers` return the eligible names, then delete `screens/meeting/approvers.ts`.
- [ ] Add `RunService.finished(evaluation_id)` in place of the polling loops (meetings, eval, run SSE).
- [ ] Replace `runner._waiting_or_running` with `len(self._tasks)` (confirm first).
- [ ] Merge the four meeting dicts into one `_Meeting` record. This would also fix the `_people` leak, so do it together with that bug.
- [ ] Put `voice` on `Services` instead of `app.state` (the tests build the app differently).
- [ ] One shared `rule_problems()` for `guards` and `review` (their messages differ). Same for one name normalizer (the detector strips punctuation and `name_key` doesn't).
- [ ] `llm.structured_call` still reads the reply text two different ways.
- [ ] Frontend:
  - a generic `useEventStream`; only the URL and the dedupe are shared now
  - an `errorMessage()` helper, which the lint rules block because catch variables are `unknown`
  - passing `ApiError` to screens

## Decide

- [ ] Delete `ai/decision_model.py` (unused) and the `cloudflare` SDK dependency. Keep the Cloudflare settings, which precedent embeddings use.
- [ ] Delete `data/scripts/check_file.py`, which repeats part of `check_corpus.py`.
- [ ] `data/templates/drive-download-…zip` is tracked in git. Confirm it's needed.
- [ ] `docs/fp3-alpha-plan.md` and `docs/fp3-alpha-plan-typescript.md` overlap.

## Follow-ups from removing the webhook

- [ ] `docs/fp4-meeting-approvals-plan.md` still describes the webhook flow.
- [ ] Check that the ElevenLabs agent no longer uses a `{{session_token}}` dynamic variable or the `submit_decision` webhook tool.
- [ ] Update PR #8's description ("The older `submit_decision` webhook … still exists"), and remove `ELEVENLABS_WEBHOOK_SECRET` from Render.
