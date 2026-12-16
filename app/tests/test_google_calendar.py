"""Google Calendar holds: sign-in, busy/free, the R3.x checks, and creating approved holds."""

import base64
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from cryptography.fernet import Fernet
from fakes import POLICY, FakeCalendar, make_services, open_client, script
from pydantic import SecretStr, ValidationError

from kangaroo.ai.tools.evidence import build_evidence_tools
from kangaroo.app import create_app
from kangaroo.config import Settings
from kangaroo.db.memory import InMemoryRepository
from kangaroo.integrations.google_calendar import (
    Busy,
    CalendarError,
    GoogleCalendar,
    TokenCipher,
    id_token_email,
)
from kangaroo.integrations.holds import HoldError, availability, plan_hold
from kangaroo.live.board import Participant, board_evidence
from kangaroo.models.case import Case, CaseContent
from kangaroo.models.decision import (
    ActionDraft,
    Decision,
    Operation,
    ProposedAction,
    Restrictiveness,
    Verdict,
)
from kangaroo.review import ReviewError, ReviewService

KEY = Fernet.generate_key().decode()
TZ = "America/New_York"
MAYA = "maya@team.test"
TOM = "tom@team.test"
ROSTER = {
    "maya-chen": {"name": "Maya Chen", "role": "engineer", "email": MAYA},
    "tom-reyes": {"name": "Tom Reyes", "role": "engineer", "email": TOM},
    "sam": {"name": "Sam", "role": "not recorded"},
}


def google_settings(**overrides: object) -> Settings:
    return Settings(
        _env_file=None,
        kangaroo_calendar="google",
        google_client_id="client-1",
        google_client_secret=SecretStr("shh"),
        kangaroo_secret_key=SecretStr(KEY),
        **overrides,
    )


def id_token(email: str) -> str:
    claims = base64.urlsafe_b64encode(json.dumps({"email": email}).encode()).decode().rstrip("=")

    return f"header.{claims}.signature"


def tomorrow_at(hour: int) -> datetime:
    from zoneinfo import ZoneInfo

    day = datetime.now(ZoneInfo(TZ)).date() + timedelta(days=1)

    return datetime(day.year, day.month, day.day, hour, tzinfo=ZoneInfo(TZ))


class FakeGoogle:
    """Google's token, freeBusy and events endpoints, as an httpx transport."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.busy: dict[str, object] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path

        if path == "/token":
            form = parse_qs(request.content.decode())

            if form["grant_type"] == ["authorization_code"]:
                return httpx.Response(
                    200,
                    json={
                        "access_token": "access-1",
                        "expires_in": 3600,
                        "refresh_token": "refresh-1",
                        "id_token": id_token("host@team.test"),
                        "scope": "openid email",
                    },
                )

            return httpx.Response(200, json={"access_token": "access-2", "expires_in": 3600})

        if path == "/revoke":
            return httpx.Response(200)

        if path.endswith("/freeBusy"):
            return httpx.Response(200, json={"calendars": self.busy})

        if path.endswith("/events"):
            return httpx.Response(200, json={"id": "evt-9", "htmlLink": "https://cal.test/evt-9"})

        return httpx.Response(404)


def google_client(fake: FakeGoogle, repo: InMemoryRepository | None = None) -> GoogleCalendar:
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake))

    return GoogleCalendar(google_settings(), repo or InMemoryRepository(), http)


# --- the Google client -----------------------------------------------------------------


def test_the_token_cipher_round_trips_and_needs_a_key() -> None:
    cipher = TokenCipher(KEY)

    assert cipher.decrypt(cipher.encrypt("refresh-1")) == "refresh-1"
    assert cipher.encrypt("refresh-1") != "refresh-1"

    with pytest.raises(CalendarError, match="KANGAROO_SECRET_KEY"):
        TokenCipher("")


def test_missing_settings_are_named() -> None:
    calendar = GoogleCalendar(
        Settings(_env_file=None, kangaroo_secret_key=SecretStr(KEY)), InMemoryRepository()
    )

    assert calendar.missing_settings == ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"]
    assert calendar.configured is False


def test_the_email_comes_from_the_id_token() -> None:
    assert id_token_email(id_token("host@team.test")) == "host@team.test"

    with pytest.raises(CalendarError):
        id_token_email("not-a-jwt")


def test_the_consent_url_asks_for_offline_access_and_carries_the_state() -> None:
    url = urlparse(google_client(FakeGoogle()).authorization_url("state-1"))
    query = parse_qs(url.query)

    assert url.netloc == "accounts.google.com"
    assert query["state"] == ["state-1"]
    assert query["access_type"] == ["offline"]
    assert "calendar.events.freebusy" in query["scope"][0]


async def test_sign_in_stores_the_refresh_token_encrypted() -> None:
    repo = InMemoryRepository()
    calendar = google_client(FakeGoogle(), repo)

    assert await calendar.finish_sign_in("code-1") == "host@team.test"

    stored = await repo.get_google_connection()

    assert stored is not None
    assert stored.email == "host@team.test"
    assert stored.refresh_token != "refresh-1"
    assert TokenCipher(KEY).decrypt(stored.refresh_token) == "refresh-1"
    assert await calendar.connected_email() == "host@team.test"


async def test_free_busy_maps_busy_blocks_and_marks_hidden_calendars_unknown() -> None:
    fake = FakeGoogle()
    fake.busy = {
        MAYA: {"busy": [{"start": "2026-12-16T19:00:00Z", "end": "2026-12-16T20:00:00Z"}]},
        TOM: {"busy": [], "errors": [{"domain": "global", "reason": "notFound"}]},
    }
    calendar = google_client(fake)
    await calendar.finish_sign_in("code-1")
    start = datetime(2026, 12, 16, tzinfo=UTC)

    found = await calendar.free_busy([MAYA, TOM], start, start + timedelta(days=1))

    assert found[MAYA] == [
        Busy(datetime(2026, 12, 16, 19, tzinfo=UTC), datetime(2026, 12, 16, 20, tzinfo=UTC))
    ]
    assert found[TOM] is None
    assert fake.requests[-1].headers["Authorization"] == "Bearer access-1"


async def test_a_hold_is_tentative_and_sends_no_invitations_by_default() -> None:
    fake = FakeGoogle()
    calendar = google_client(fake)
    await calendar.finish_sign_in("code-1")
    calendar._access = None  # force a refresh from the stored token
    start = tomorrow_at(14)

    event = await calendar.create_hold(
        "Sync", "notes", start, start + timedelta(minutes=30), [MAYA]
    )
    sent = fake.requests[-1]

    assert event.url == "https://cal.test/evt-9"
    assert sent.url.params["sendUpdates"] == "none"
    assert json.loads(sent.content)["status"] == "tentative"
    assert json.loads(sent.content)["attendees"] == [{"email": MAYA}]
    assert sent.headers["Authorization"] == "Bearer access-2"


async def test_calls_before_connecting_say_so() -> None:
    with pytest.raises(CalendarError, match="isn't connected"):
        await google_client(FakeGoogle()).free_busy([MAYA], tomorrow_at(9), tomorrow_at(10))


# --- availability and the R3.x checks ---------------------------------------------------


async def test_availability_reports_busy_free_and_unknown_without_titles() -> None:
    start = tomorrow_at(14)
    calendar = FakeCalendar(busy={MAYA: [Busy(start, start + timedelta(hours=1))], TOM: None})

    found = await availability(
        calendar,
        {"roster": ROSTER},
        TZ,
        ["Maya Chen", "Tom Reyes", "Sam", "Priya"],
        start.isoformat(),
        (start + timedelta(minutes=30)).isoformat(),
    )
    people = found["calendar_availability"]

    assert people["maya-chen"]["free_at_proposed_slot"] is False
    assert people["maya-chen"]["busy"] == ["14:00-15:00 busy"]
    assert people["maya-chen"]["within_working_hours"] is True
    assert (
        people["tom-reyes"]["free_at_proposed_slot"] == "unknown: calendar not shared with the host"
    )
    assert people["sam"]["free_at_proposed_slot"] == "unknown: no email on the roster"
    assert found["unresolved_attendees"] == ["Priya"]
    # Only people with an email are asked for, over the slot's whole local day.
    emails, day_start, day_end = calendar.queries[0]
    assert emails == [MAYA, TOM]
    assert day_end - day_start == timedelta(days=1)


def hold(**overrides: object) -> ActionDraft:
    start = tomorrow_at(14)
    fields = {
        "title": "Invoice job walkthrough",
        "body": "Tentative hold.",
        "start": start.isoformat(),
        "end": (start + timedelta(minutes=30)).isoformat(),
        "attendees": ["Maya Chen", "Tom Reyes"],
    }

    return ActionDraft.model_validate({**fields, **overrides})


def test_a_complete_hold_resolves_its_attendees() -> None:
    plan = plan_hold(hold(), {"roster": ROSTER}, TZ)

    assert [a.email for a in plan.attendees] == [MAYA, TOM]
    assert plan.end - plan.start == timedelta(minutes=30)


def test_a_time_without_an_offset_is_read_in_the_meeting_zone() -> None:
    plan = plan_hold(
        hold(start=tomorrow_at(14).replace(tzinfo=None).isoformat()), {"roster": ROSTER}, TZ
    )

    assert plan.start == tomorrow_at(14)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"start": "", "end": ""}, "no start and end"),
        ({"end": (tomorrow_at(14) + timedelta(minutes=90)).isoformat()}, "at most 60"),
        ({"end": tomorrow_at(13).isoformat()}, "ends before"),
        ({"attendees": []}, "no attendees"),
        ({"attendees": ["Maya Chen", "Priya"]}, "Not in the meeting roster: Priya"),
        ({"attendees": ["Sam"]}, "No email on the roster for Sam"),
    ],
)
def test_a_hold_that_breaks_policy_is_refused(overrides: dict, message: str) -> None:
    with pytest.raises(HoldError, match=message):
        plan_hold(hold(**overrides), {"roster": ROSTER}, TZ)


def test_a_past_hold_is_refused() -> None:
    past = datetime.now(UTC) - timedelta(hours=2)
    late = hold(start=past.isoformat(), end=(past + timedelta(minutes=30)).isoformat())

    with pytest.raises(HoldError, match="already passed"):
        plan_hold(late, {"roster": ROSTER}, TZ)


# --- the evidence tool -------------------------------------------------------------------


def live_case(live: bool = True) -> Case:
    evidence: dict = {"roster": ROSTER, **({"live_calendar": True} if live else {})}
    content = CaseContent.model_validate(
        {
            "meeting_id": "LIVE-1",
            "meeting_type": "live",
            "meeting_date": tomorrow_at(9).date() - timedelta(days=1),
            "meeting_weekday": "Tuesday",
            "meeting_timezone": TZ,
            "segments": [],
            "candidate_action": "Hold 30 minutes with Maya and Tom tomorrow at 2pm",
            "evidence": evidence,
        }
    )

    return Case(id="C-900", content=content)


async def test_a_live_meeting_checks_the_real_calendar() -> None:
    start = tomorrow_at(14)
    calendar = FakeCalendar(busy={MAYA: [Busy(start, start + timedelta(hours=1))]})
    tools = {t.name: t for t in build_evidence_tools(live_case(), calendar)}

    result = json.loads(
        await tools["check_availability"].ainvoke(
            {
                "attendees": ["Maya Chen"],
                "start": start.isoformat(),
                "end": tomorrow_at(15).isoformat(),
            }
        )
    )

    assert result["source"] == "calendar"
    assert result["content"]["calendar_availability"]["maya-chen"]["free_at_proposed_slot"] is False


def test_other_cases_keep_their_recorded_snapshot() -> None:
    calendar = FakeCalendar()

    for tools in (
        build_evidence_tools(live_case(live=False), calendar),
        build_evidence_tools(live_case()),
    ):
        check = next(t for t in tools if t.name == "check_availability")
        assert check.args == {}


def test_the_live_board_marks_live_calendar_and_lists_emails() -> None:
    people = [Participant(name="Maya Chen", role="engineer", email=MAYA)]

    evidence = board_evidence(people, [], [], "Hold with Maya", live_calendar=True)

    assert evidence["live_calendar"] is True
    assert evidence["roster"]["maya-chen"]["email"] == MAYA
    assert "live_calendar" not in board_evidence(people, [], [], "Hold with Maya")


def test_a_roster_email_must_look_like_one() -> None:
    with pytest.raises(ValidationError, match="email"):
        Participant(name="Maya", role="engineer", email="not an email")


# --- approving a hold -------------------------------------------------------------------


async def pending_hold(repo: InMemoryRepository, case: Case, draft: ActionDraft) -> uuid.UUID:
    await repo.upsert_cases([case], source="custom")
    evaluation_id = uuid.uuid4()
    await repo.create_evaluation(evaluation_id, case.id, {}, POLICY.version, None)
    decision = Decision(
        verdict=Verdict.VIOLATION,
        tier="T3",
        rule_ids=["R3.3"],
        rationale="tentative hold",
        proposed_action=ProposedAction(
            restrictiveness=Restrictiveness.FLAG,
            summary="Create the hold as tentative.",
            requires_approval=True,
            operation=Operation.CREATE_HOLD,
            draft=draft,
        ),
        policy_version=POLICY.version,
    )
    await repo.complete_evaluation(evaluation_id, decision, None, ["Sam"], [])

    return evaluation_id


async def test_approving_a_live_hold_creates_it_on_google() -> None:
    repo, calendar = InMemoryRepository(), FakeCalendar()
    evaluation_id = await pending_hold(repo, live_case(), hold())

    await ReviewService(repo, POLICY, calendar).approve(evaluation_id, "Maya Chen", "")
    [action] = await repo.list_actions(evaluation_id)

    assert action.external_url == "https://calendar.test/evt1"
    assert calendar.holds[0]["attendees"] == [MAYA, TOM]
    assert "approved by Maya Chen" in calendar.holds[0]["description"]
    assert (await repo.get_evaluation(evaluation_id)).review_status == "approved"


async def test_someone_busy_at_approval_time_stops_the_hold() -> None:
    start = tomorrow_at(14)
    repo = InMemoryRepository()
    calendar = FakeCalendar(busy={TOM: [Busy(start, start + timedelta(minutes=15))]})
    evaluation_id = await pending_hold(repo, live_case(), hold())

    with pytest.raises(ReviewError, match="Tom Reyes became busy"):
        await ReviewService(repo, POLICY, calendar).approve(evaluation_id, "Maya Chen", "")

    assert calendar.holds == []
    assert await repo.list_actions(evaluation_id) == []
    assert (await repo.get_evaluation(evaluation_id)).review_status == "pending"


async def test_a_corpus_hold_stays_simulated_even_with_google_on() -> None:
    repo, calendar = InMemoryRepository(), FakeCalendar()
    evaluation_id = await pending_hold(repo, live_case(live=False), hold())

    await ReviewService(repo, POLICY, calendar).approve(evaluation_id, "Maya Chen", "")
    [action] = await repo.list_actions(evaluation_id)

    assert calendar.holds == []
    assert action.external_url == ""


# --- the API -----------------------------------------------------------------------------


async def google_app(tmp_path: Path, fake: FakeGoogle):
    services = await make_services(script("T3", ["R3.3"]))
    services.calendar = google_client(fake, services.repo)

    return create_app(services, google_settings(), frontend_dist=tmp_path)


async def test_status_says_when_google_is_off(tmp_path: Path) -> None:
    from fakes import settings

    app = create_app(
        await make_services(script("T3", ["R3.3"])), settings(), frontend_dist=tmp_path
    )

    async for client in open_client(app):
        status = (await client.get("/api/google/status")).json()
        connect = await client.get("/api/google/connect", follow_redirects=False)

    assert status["enabled"] is False
    assert status["connected"] is False
    assert connect.status_code == 409


async def test_connecting_and_disconnecting_the_host(tmp_path: Path) -> None:
    fake = FakeGoogle()
    app = await google_app(tmp_path, fake)

    async for client in open_client(app):
        connect = await client.get("/api/google/connect", follow_redirects=False)
        state = parse_qs(urlparse(connect.headers["location"]).query)["state"][0]
        forged = await client.get(
            "/api/google/callback", params={"state": "forged", "code": "c"}, follow_redirects=False
        )
        back = await client.get(
            "/api/google/callback", params={"state": state, "code": "c"}, follow_redirects=False
        )
        replayed = await client.get(
            "/api/google/callback", params={"state": state, "code": "c"}, follow_redirects=False
        )
        connected = (await client.get("/api/google/status")).json()
        await client.post("/api/google/disconnect")
        after = (await client.get("/api/google/status")).json()

    assert connect.status_code == 307
    assert "google=error" in forged.headers["location"]
    assert back.headers["location"].startswith("/?google=connected")
    assert back.headers["location"].endswith("#/meeting")
    assert "google=error" in replayed.headers["location"]
    assert connected == {
        "enabled": True,
        "configured": True,
        "missing": [],
        "connected": True,
        "email": "host@team.test",
    }
    assert after["connected"] is False
    assert fake.requests[-1].url.path == "/revoke"


async def test_the_callback_needs_no_access_token_but_status_does(tmp_path: Path) -> None:
    services = await make_services(script("T3", ["R3.3"]))
    services.calendar = google_client(FakeGoogle(), services.repo)
    app = create_app(
        services, google_settings(kangaroo_access_token=SecretStr("tok")), frontend_dist=tmp_path
    )

    async for client in open_client(app):
        status = await client.get("/api/google/status")
        callback = await client.get(
            "/api/google/callback", params={"state": "x"}, follow_redirects=False
        )

    assert status.status_code == 401
    assert callback.status_code == 307


async def test_a_live_meeting_takes_the_hosts_time_zone(tmp_path: Path) -> None:
    from fakes import settings

    app = create_app(
        await make_services(script("T3", ["R3.3"])), settings(), frontend_dist=tmp_path
    )

    async for client in open_client(app):
        good = await client.post("/api/meetings/live", json={"timezone": TZ})
        bad = await client.post("/api/meetings/live", json={"timezone": "Mars/Olympus"})
        meeting = (await client.get(f"/api/meetings/{good.json()['meeting_id']}")).json()
        await client.post(f"/api/meetings/{good.json()['meeting_id']}/end")

    assert good.status_code == 201
    assert bad.status_code == 422
    assert meeting["source_case_id"] == "BLANK"


def test_the_action_agent_gets_the_date_zone_and_roster_for_a_hold() -> None:
    from kangaroo.ai.agents.action import action_messages

    decision = Decision(
        verdict=Verdict.VIOLATION,
        tier="T3",
        rule_ids=["R3.3"],
        rationale="tentative",
        proposed_action=ProposedAction(
            restrictiveness=Restrictiveness.FLAG,
            summary="Create the hold as tentative.",
            requires_approval=True,
            operation=Operation.CREATE_HOLD,
        ),
        policy_version=POLICY.version,
    )
    prompt = action_messages(decision, "Hold with Maya", live_case())[1].content

    assert TZ in prompt
    assert "Maya Chen, Sam, Tom Reyes" in prompt
    assert "ISO 8601" in prompt
