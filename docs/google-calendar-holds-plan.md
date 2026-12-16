# Plan: real Google Calendar holds (Option A: the host's account)

Status: v2, built. The Google API details were checked against Google's docs. Changes from v1:
- Scopes are `calendar.events.owned` and `calendar.events.freebusy` (the narrowest that work),
  plus `openid email`; the host's email comes from the ID token, with no userinfo call.
- Google doesn't promise that `sendUpdates=none` still puts the event on attendees' calendars, so
  `GOOGLE_SEND_UPDATES` makes it a setting (default `none`, per R3.3).
- Only blank-board live meetings use the real calendar; a live meeting on a stored case keeps its
  recorded evidence.
- Holds longer than 60 minutes are refused outright. "Unless a longer one was asked for" isn't
  modeled yet.

## Goal
When a meeting approves a `create_hold`, Kangaroo creates a real **tentative** event, with the
attendees on it, on the meeting host's Google Calendar. Before anyone approves, the agents check
each attendee's real busy/free blocks. Everything else stays as it is: one shared laptop, the same
meeting room, the same approval card.

## Decisions (agreed)
- **One Google connection: the host's.** The host signs in once on the shared laptop. No per-person
  accounts and no multi-device rooms (that's a later Option B).
- **Attendees are identified by email.** The roster form ("add yourself with your role") gains an
  email field. The host types each person's email once, and it's remembered like the roster.
- **Busy/free only.** Kangaroo reads busy blocks, never event titles, even where the host could see
  more. Titles never reach an LLM prompt or a stored trace.
- **No LLM holds the token.** Reading free/busy is a code tool that returns a summary. Creating the
  event is plain code that runs only after a person approves (the existing `execute` path).
- **Simulated stays the default.** `KANGAROO_CALENDAR=simulated|google`. The eval, the tests and the
  corpus cases never touch Google.

## Who confirms the time (what the policy already says)
`data/policy.md` T3 and R3.1 to R3.3 decide this:
1. **Availability is checked automatically, not by asking people.** R3.2 says every required
   attendee's working hours and conflicts must be checked. The evidence agent does this with
   free/busy. An attendee whose calendar the host can't see comes back **unknown**, never "free".
2. **One person approves, not everyone.** R3.3 says approval comes from *a required attendee who is
   not a proposer*. That's today's approval card, and the approver rules already handle it
   (`live/approvers.py`).
3. **Everyone else answers in Google Calendar.** The event is tentative and lists all required
   attendees, so each person can accept or decline it in their own calendar. R3.3 also says
   *no confirmed invitations*, so by default we create it with `sendUpdates=none` (no invitation
   emails). The event still appears on attendees' calendars, depending on each person's
   "add invitations" setting (verify).
4. **Fresh check at approval.** R3.2 wants a fresh availability check before creation, so `execute`
   re-runs free/busy. If someone became busy since the check, creation is refused and the run goes
   back to pending with the reason.

A "does this work for everyone?" poll in the meeting is possible later. The policy doesn't require
it, and the steps above already cover it.

## What exists to build on
- Calendar evidence has a fixed shape in the corpus (e.g. K-062): `calendar_availability` keyed by
  roster ID (`working_hours`, `busy`, `tz`, `proposed_slot_local`, `free_at_proposed_slot`) and
  `hold_draft` (`start`, `end`, `required_attendees`, `status: tentative`, `send_invitations: false`).
  The agents and prompts already understand it.
- `check_availability` (ai/tools/evidence.py) returns that evidence from the case snapshot. It takes
  no arguments, because corpus cases come with the slot already decided.
- Live meetings build evidence in `board_evidence` (live/board.py): roster plus board tickets.
- `execute` (review.py) runs the approved operation through `perform_action` (ai/tools/actions.py),
  which today only writes a `SimulatedActionRow`.
- `ActionDraft` is just `title` and `body`. A real event needs a start, an end and attendees.

## Design

### 1. Host sign-in (backend)
- Settings: `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI`, `KANGAROO_CALENDAR`,
  and `KANGAROO_SECRET_KEY` (encrypts the stored refresh token).
- Scopes: `openid email`, `https://www.googleapis.com/auth/calendar.freebusy` and
  `https://www.googleapis.com/auth/calendar.events`. Check whether a narrower events scope still
  allows inserting events with attendees (verify).
- Routes (new `api/routes/google.py`):
  - `GET /api/google/connect`: redirects to Google's consent screen (`access_type=offline`,
    `prompt=consent`) with a one-time `state` value.
  - `GET /api/google/callback`: checks `state`, exchanges the code, stores the refresh token and the
    host's email. Exempt from the access-token check (Google's redirect can't carry it); `state` is
    what guards it.
  - `GET /api/google/status`: `{connected, email}`.
  - `POST /api/google/disconnect`: deletes the stored token.
- Storage: a `google_connection` table with a single host row: email, encrypted refresh token,
  scopes, connected_at. One Alembic migration.
- Calls Google directly with `httpx` (already async) instead of adding Google's SDKs.
  - Token: `POST https://oauth2.googleapis.com/token` (verify)
  - Consent: `https://accounts.google.com/o/oauth2/v2/auth` (verify)

### 2. Calendar client (`kangaroo/integrations/google_calendar.py`)
A small protocol with three implementations: Google, simulated and a test fake.
- `free_busy(emails, start, end, tz) -> {email: Busy | Unknown}`
  - `POST /calendar/v3/freeBusy` with `items: [{id: email}]`. The answer gives `busy: [{start, end}]`
    per calendar, or `errors` when the host can't see it. Errors become `Unknown`.
  - The window and calendar count per request are capped (verify), so query only the hold's day.
- `create_tentative_hold(title, description, start, end, attendee_emails) -> {event_id, url}`
  - `POST /calendar/v3/calendars/primary/events?sendUpdates=none` with `status: "tentative"`
    (verify). Returns `id` and `htmlLink`.
- Refreshes the access token as needed. Its errors are clear and never include the token.

### 3. Roster email
- `Participant.email` (optional, validated). `roster_of` / `board_evidence` include it, plus each
  person's `tz` and `hours` (default: the meeting's time zone, 09:00 to 17:00, since free/busy
  doesn't expose other people's working hours).
- Frontend: email input in `AddPersonForm`, saved in `people.ts` with the rest of the roster.

### 4. A structured hold draft
- For `create_hold`, the action agent also fills `start`, `end` (ISO with offset) and `attendees`
  (roster names). Add these as optional fields on `ActionDraft` (or as a `HoldDetails` attached to
  it), and update the action prompt.
- Guards in code, not prompts:
  - every attendee resolves to a roster entry with an email (else `needs_info` and
    `request_clarification`, R3.1);
  - at most 60 minutes unless longer was asked for (R3.3);
  - the end is after the start, and the start is in the future.

### 5. Live availability tool
- Live meetings with Google connected get a parameterized `check_availability(attendees, start, end)`.
  The evidence agent reads the proposed slot from the transcript and calls it.
- It resolves names to emails through the roster, calls `free_busy`, and returns the **same shape as
  the corpus** (`calendar_availability` per person, with `busy` as plain `HH:MM-HH:MM` blocks and no
  titles, plus `free_at_proposed_slot: true | false | "unknown"`). The adjudicator and the prompts
  need no new vocabulary.
- Corpus cases keep the snapshot tool. `board_evidence` adds `"live_calendar": true` when Google is
  connected, and the tool builder picks the version from that flag. The eval is untouched.

### 6. Running the approved hold
- In `execute`: for `create_hold` with `KANGAROO_CALENDAR=google`, re-run `free_busy` for the exact
  slot (R3.2's fresh check). If anyone is now busy, raise. The existing rollback puts the run back
  to pending, and the card shows why.
- Otherwise call `create_tentative_hold` and keep the local action record, with new
  `external_id` and `external_url` columns (same migration as 1).
- Simulated mode is unchanged.

### 7. Frontend
- **Connect Google Calendar** (the Policy screen or the sidebar footer): "Connected as host@…",
  plus a Disconnect button.
- Approved hold cards and the run's action list: **Open in Google Calendar →** (`external_url`).
- The free/busy result already shows in the trace as the `check_availability` tool result.
  Make the unknowns read clearly ("Priya: unknown, calendar not shared with host").

## Steps, in order
1. Settings, `google_connection` table, `external_id`/`external_url` columns, migration.
2. OAuth routes, token encryption, `/status`; a manual check that connecting works.
3. Calendar client: Google, simulated and fake; tests for free/busy mapping (busy, free, unknown).
4. Roster email (backend and frontend).
5. Structured hold draft, prompt update, guards; tests.
6. Live `check_availability`; tests with the fake client; confirm the corpus cases still use the
   snapshot.
7. `execute` creates the hold, with the fresh check and rollback; tests.
8. Frontend: connect card, event link.
9. End-to-end with a real account: a live meeting proposes "hold 30 minutes with Maya tomorrow at
   2pm" → availability in the trace → a non-proposer approves → a tentative event on the host's
   calendar with Maya listed.

## What you need to set up (once)
1. A Google Cloud project; turn on the **Google Calendar API**.
2. OAuth consent screen: External, **Testing** mode, with each teammate's Google account added as a
   test user. Expect an "unverified app" warning for the calendar scopes; that's normal in testing.
3. An OAuth client of type **Web application**, with the redirect URI
   `http://localhost:5173/api/google/callback` (through the Vite proxy) and, if deployed, the Render URL.
4. Put the client ID and secret in `app/.env`, and generate `KANGAROO_SECRET_KEY`.

## Open questions
- Send invitation emails (`sendUpdates=all`) as an opt-in? R3.3 says no confirmed invitations, so
  the default is none.
- Who is the host when the app is deployed for several teams? (Fine for now: one connection.)
- Next, GitHub Projects `file_ticket` / `link_ticket` reuse steps 2, 6 and 7 with a team token.
