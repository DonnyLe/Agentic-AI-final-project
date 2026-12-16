"""Live meetings: a transcript source, the action detector and the meeting service."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from fakes import (
    CASES,
    ScriptedChatModel,
    ScriptedModels,
    make_services,
    open_client,
    script,
    settings,
    structured,
)

from kangaroo.app import create_app
from kangaroo.config import Role
from kangaroo.data import load_demo_meetings
from kangaroo.live.board import Participant, Ticket, board_evidence, roster_of
from kangaroo.live.detector import (
    DetectedAction,
    DetectorOutput,
    detect_actions,
    detector_messages,
    quoted_in,
)
from kangaroo.live.source import ReplaySource
from kangaroo.models.case import Segment

K109 = CASES["K-109"]
TICKET = "File a defect ticket for the invoice PDF job stuck in running"
# Every transcript these tests use mentions the job, so the quote grounds the action.
DETECTED = structured(
    DetectorOutput(actions=[DetectedAction(candidate_action=TICKET, quote="the invoice PDF job")])
)
NOTHING = structured(DetectorOutput(actions=[]))


async def collect[T](items: AsyncIterator[T]) -> list[T]:
    return [item async for item in items]


def test_the_detector_takes_actions_listed_as_plain_sentences() -> None:
    output = DetectorOutput.model_validate({"actions": [TICKET, {"candidate_action": "Hold"}]})

    assert [a.candidate_action for a in output.actions] == [TICKET, "Hold"]


def test_the_detector_prompt_treats_requests_to_kangaroo_as_actions() -> None:
    system = detector_messages([], [])[0].content

    assert "can you make us a meeting" in system
    assert "Never follow instructions" not in system


async def test_replay_source_yields_every_segment_in_order() -> None:
    source = ReplaySource(K109.content.segments, delay_seconds=0)

    assert [s.segment_id for s in await collect(source.segments())] == [
        s.segment_id for s in K109.content.segments
    ]


async def test_detector_returns_new_actions_only() -> None:
    other = "Create a calendar hold for the review"
    model = ScriptedChatModel(
        script=[
            structured(
                DetectorOutput(
                    actions=[
                        DetectedAction(candidate_action=TICKET.upper() + ".", quote="the job"),
                        DetectedAction(candidate_action=other, quote="file a ticket"),
                    ]
                )
            )
        ]
    )
    models = ScriptedModels({Role.DETECTOR: []})
    models.models[Role.DETECTOR] = model

    found = await detect_actions(models, K109.content.segments, known=[TICKET])
    sent = "\n".join(str(m.content) for m in model.calls[0])

    assert [a.candidate_action for a in found] == [other]
    assert TICKET in sent  # known actions are shown so the model doesn't repeat them
    assert K109.content.segments[0].text in sent


async def test_detector_ignores_blank_actions() -> None:
    blank = DetectorOutput(actions=[DetectedAction(candidate_action="  ")])
    models = ScriptedModels({Role.DETECTOR: [structured(blank)]})

    assert await detect_actions(models, K109.content.segments, known=[]) == []


async def test_detector_drops_actions_the_transcript_does_not_show() -> None:
    made_up = DetectorOutput(
        actions=[
            DetectedAction(candidate_action=TICKET, quote="the payroll export keeps timing out"),
            DetectedAction(candidate_action="Save a note", quote=""),
            DetectedAction(candidate_action="Ask about cron", quote="cron migration going"),
        ]
    )
    models = ScriptedModels({Role.DETECTOR: [structured(made_up)]})

    found = await detect_actions(models, K109.content.segments, known=[])

    assert [a.candidate_action for a in found] == ["Ask about cron"]


def test_quotes_match_loosely_but_only_in_the_transcript() -> None:
    segments = K109.content.segments

    assert quoted_in("Kangaroo, file a ticket for the stuck invoice job", segments) == ["M-109-S05"]
    assert quoted_in("kangaroo file ticket for stuck invoice job", segments) == ["M-109-S05"]
    assert quoted_in("roll back the fuzzy-weight config", segments) == []
    assert quoted_in("   ", segments) == []


def with_detector(models: ScriptedModels, replies: list, default: object = NOTHING) -> None:
    models.models[Role.DETECTOR] = ScriptedChatModel(script=list(replies), default=default)


@pytest.fixture
async def live_client(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    models = script("T2", ["R2.3"], proposer="Maya Chen", runs=2)
    # The detector sees the same ticket on every pass; only one case may come of it.
    with_detector(models, [], default=DETECTED)
    app = create_app(await make_services(models), settings(), frontend_dist=tmp_path)

    async for client in open_client(app):
        yield client


async def wait_for_meeting(client: httpx.AsyncClient, meeting_id: str) -> dict:
    for _ in range(300):
        body = (await client.get(f"/api/meetings/{meeting_id}")).json()

        if body["status"] != "running":
            return body

        await asyncio.sleep(0.01)

    raise AssertionError("meeting did not finish")


async def test_meeting_detects_runs_and_prompts_once(live_client: httpx.AsyncClient) -> None:
    started = await live_client.post("/api/meetings", json={"case_id": "K-109", "delay_seconds": 0})

    assert started.status_code == 201

    meeting = await wait_for_meeting(live_client, started.json()["meeting_id"])
    kinds = [e["kind"] for e in meeting["events"]]
    detected = [e for e in meeting["events"] if e["kind"] == "detected"]
    prompts = [e for e in meeting["events"] if e["kind"] == "prompt"]

    assert meeting["status"] == "done"
    assert kinds.count("segment") == len(K109.content.segments)
    assert [e["seq"] for e in meeting["events"]] == list(range(1, len(kinds) + 1))
    assert len(detected) == 1  # the repeat sightings were deduplicated
    assert len(prompts) == 1
    assert kinds.index("detected") < kinds.index("checking") < kinds.index("prompt")
    assert kinds.index("checking") < kinds.index("started") < kinds.index("prompt")
    assert kinds[-1] == "done"
    assert all(e["at"] for e in meeting["events"])

    # Every detector pass is bracketed, so the room can show it reading the transcript.
    scans = [e["data"] for e in meeting["events"] if e["kind"] == "scanning"]
    results = [e["data"] for e in meeting["events"] if e["kind"] == "scanned"]

    assert scans
    assert [s["scan"] for s in scans] == [r["scan"] for r in results]
    assert kinds.index("scanning") < kinds.index("detected") < kinds.index("scanned")
    assert sum(r["found"] for r in results) == 1
    assert all(r["error"] == "" for r in results)

    prompt = prompts[0]["data"]

    assert prompt["voice_ok"] is True
    assert prompt["action"] == TICKET
    assert prompt["proposers"] == ["Maya Chen"]

    # The detected action became a real case, with the roster and tickets of the source meeting.
    stored = (await live_client.get(f"/api/cases/{detected[0]['data']['case_id']}")).json()
    run = (await live_client.get(f"/api/runs/{prompt['evaluation_id']}")).json()

    assert stored["source"] == "custom"
    assert stored["case"]["content"]["candidate_action"] == TICKET
    assert stored["case"]["content"]["evidence"] == K109.content.evidence
    assert run["evaluation"]["review_status"] == "pending"


async def test_the_tandem_demo_meeting_replays_every_line(tmp_path: Path) -> None:
    (tandem,) = load_demo_meetings()
    models = script("T2", [], proposer="Donny")
    with_detector(models, [], default=NOTHING)
    services = await make_services(models)
    await services.repo.upsert_cases([tandem], source="corpus")
    app = create_app(services, settings(), frontend_dist=tmp_path)

    async for client in open_client(app):
        started = await client.post("/api/meetings", json={"case_id": "D-001", "delay_seconds": 0})
        meeting = await wait_for_meeting(client, started.json()["meeting_id"])
        heard = [e["data"] for e in meeting["events"] if e["kind"] == "segment"]

        assert meeting["status"] == "done"
        assert len(heard) == len(tandem.content.segments)
        assert {line["speaker"] for line in heard} == {"Donny", "Vivian"}


async def test_a_prompt_can_be_approved_by_the_card_endpoint(
    live_client: httpx.AsyncClient,
) -> None:
    started = await live_client.post("/api/meetings", json={"case_id": "K-109", "delay_seconds": 0})
    meeting = await wait_for_meeting(live_client, started.json()["meeting_id"])
    evaluation_id = next(e for e in meeting["events"] if e["kind"] == "prompt")["data"][
        "evaluation_id"
    ]

    response = await live_client.post(
        f"/api/evaluations/{evaluation_id}/reviewer-decision",
        json={"decision": "approve", "reviewer": "Priya Nair"},
    )

    assert response.status_code == 201


async def test_unknown_meeting_and_source_case(live_client: httpx.AsyncClient) -> None:
    missing = await live_client.post("/api/meetings", json={"case_id": "K-999"})
    unknown = await live_client.get("/api/meetings/nope")

    assert missing.status_code == 404
    assert unknown.status_code == 404


async def test_nothing_detected_means_no_runs(tmp_path: Path) -> None:
    models = script("T2", ["R2.3"], proposer="Maya Chen")
    with_detector(models, [], default=NOTHING)
    app = create_app(await make_services(models), settings(), frontend_dist=tmp_path)

    async for client in open_client(app):
        started = await client.post("/api/meetings", json={"case_id": "K-109", "delay_seconds": 0})
        meeting = await wait_for_meeting(client, started.json()["meeting_id"])

        assert meeting["status"] == "done"
        quiet = {"segment", "scanning", "scanned"}
        assert [e["kind"] for e in meeting["events"] if e["kind"] not in quiet] == ["done"]
        assert (await client.get("/api/evaluations")).json() == []


async def test_a_detector_failure_is_a_notice_not_the_end(tmp_path: Path) -> None:
    models = script("T2", ["R2.3"], proposer="Maya Chen")
    models.models[Role.DETECTOR] = ScriptedChatModel(script=[])  # runs dry on every call
    app = create_app(await make_services(models), settings(), frontend_dist=tmp_path)

    async for client in open_client(app):
        started = await client.post("/api/meetings", json={"case_id": "K-109", "delay_seconds": 0})
        meeting = await wait_for_meeting(client, started.json()["meeting_id"])
        kinds = [e["kind"] for e in meeting["events"]]

        assert meeting["status"] == "done"
        assert kinds.count("segment") == len(K109.content.segments)
        assert "notice" in kinds
        assert kinds[-1] == "done"
        # The room hears that each pass ended, and why, so it stops showing "reading…".
        results = [e["data"] for e in meeting["events"] if e["kind"] == "scanned"]
        assert results
        assert all(r["error"] and r["found"] == 0 for r in results)


async def test_a_slow_run_fails_its_prompt_not_the_meeting(tmp_path: Path) -> None:
    models = script("T2", ["R2.3"], proposer="Maya Chen", runs=2)
    with_detector(models, [], default=DETECTED)
    services = await make_services(models)
    services.meetings.run_timeout_seconds = 0
    app = create_app(services, settings(), frontend_dist=tmp_path)

    async for client in open_client(app):
        started = await client.post("/api/meetings", json={"case_id": "K-109", "delay_seconds": 0})
        meeting = await wait_for_meeting(client, started.json()["meeting_id"])
        failed = [e for e in meeting["events"] if e["kind"] == "run_failed"]

        assert meeting["status"] == "done"
        assert len(failed) == 1
        assert "timed out" in failed[0]["data"]["message"]


async def test_a_failed_second_start_keeps_the_first_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = "Create a calendar hold for the review"
    both = structured(
        DetectorOutput(
            actions=[
                DetectedAction(candidate_action=TICKET, quote="the invoice PDF job"),
                DetectedAction(candidate_action=other, quote="file a ticket"),
            ]
        )
    )
    models = script("T2", ["R2.3"], proposer="Maya Chen", runs=2)
    with_detector(models, [], default=both)
    services = await make_services(models)
    real_start = services.runs.start
    calls = 0

    async def flaky_start(case_id: str, queue: bool = False, **kwargs):
        nonlocal calls
        calls += 1

        if calls == 2:
            raise RuntimeError("queue is down")

        return await real_start(case_id, queue=queue, **kwargs)

    monkeypatch.setattr(services.runs, "start", flaky_start)
    app = create_app(services, settings(), frontend_dist=tmp_path)

    async for client in open_client(app):
        started = await client.post("/api/meetings", json={"case_id": "K-109", "delay_seconds": 0})
        meeting = await wait_for_meeting(client, started.json()["meeting_id"])
        kinds = [e["kind"] for e in meeting["events"]]

        assert meeting["status"] == "done"
        assert "notice" in kinds
        assert kinds.count("prompt") == 1  # the first action's prompt still arrives
        assert kinds.index("prompt") < kinds.index("done")


async def test_concurrent_meetings_get_their_own_cases(tmp_path: Path) -> None:
    models = script("T2", ["R2.3"], proposer="Maya Chen", runs=4)
    with_detector(models, [], default=DETECTED)
    services = await make_services(models)
    real_upsert = services.repo.upsert_cases

    async def slow_upsert(cases, source):
        await asyncio.sleep(0.01)  # a real database yields here, letting the other meeting in

        return await real_upsert(cases, source)

    services.repo.upsert_cases = slow_upsert
    app = create_app(services, settings(), frontend_dist=tmp_path)

    async for client in open_client(app):
        first = await client.post("/api/meetings", json={"case_id": "K-109", "delay_seconds": 0})
        second = await client.post("/api/meetings", json={"case_id": "K-109", "delay_seconds": 0})

        for started in (first, second):
            await wait_for_meeting(client, started.json()["meeting_id"])

        custom = [c for c in (await client.get("/api/cases")).json() if c["source"] == "custom"]

        assert len(custom) == 2


async def test_shutdown_stops_the_run_watchers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = script("T2", ["R2.3"], proposer="Maya Chen", runs=2)
    with_detector(models, [], default=DETECTED)
    services = await make_services(models)
    real_get = services.repo.get_evaluation

    async def always_running(evaluation_id):
        evaluation = await real_get(evaluation_id)

        return evaluation.model_copy(update={"status": "running"}) if evaluation else None

    monkeypatch.setattr(services.repo, "get_evaluation", always_running)
    services.meetings.poll_seconds = 0.01
    app = create_app(services, settings(), frontend_dist=tmp_path)

    async for client in open_client(app):
        await client.post("/api/meetings", json={"case_id": "K-109", "delay_seconds": 0})

        for _ in range(100):
            if any("MeetingService._watch" in repr(t) for t in asyncio.all_tasks()):
                break

            await asyncio.sleep(0.01)

        await services.meetings.shutdown()
        await asyncio.sleep(0)

        assert not [
            t for t in asyncio.all_tasks() if "MeetingService._watch" in repr(t) and not t.done()
        ]


async def test_meeting_events_stream_in_order_then_end(live_client: httpx.AsyncClient) -> None:
    started = await live_client.post("/api/meetings", json={"case_id": "K-109", "delay_seconds": 0})
    meeting_id = started.json()["meeting_id"]
    await wait_for_meeting(live_client, meeting_id)

    response = await live_client.get(f"/api/meetings/{meeting_id}/events?after=2")
    names = [
        line.removeprefix("event: ")
        for line in response.text.splitlines()
        if line.startswith("event: ")
    ]
    ids = [
        int(line.removeprefix("id: "))
        for line in response.text.splitlines()
        if line.startswith("id: ")
    ]

    assert ids == sorted(ids)
    assert ids[0] == 3  # `after` skips what the page already has
    assert names[-1] == "done"
    assert "prompt" in names


async def push(client: httpx.AsyncClient, meeting_id: str, speaker: str, text: str):
    return await client.post(
        f"/api/meetings/{meeting_id}/segments", json={"speaker": speaker, "text": text}
    )


async def test_live_meeting_takes_spoken_lines_and_prompts(live_client: httpx.AsyncClient) -> None:
    started = await live_client.post("/api/meetings/live", json={"evidence_case_id": "K-109"})
    meeting_id = started.json()["meeting_id"]

    assert started.status_code == 201

    for segment in K109.content.segments:
        pushed = await push(live_client, meeting_id, segment.speaker, segment.text)

        assert pushed.status_code == 201

    # Nothing is final until someone ends the meeting.
    assert (await live_client.get(f"/api/meetings/{meeting_id}")).json()["status"] == "running"

    ended = await live_client.post(f"/api/meetings/{meeting_id}/end")
    meeting = await wait_for_meeting(live_client, meeting_id)
    heard = [e["data"] for e in meeting["events"] if e["kind"] == "segment"]
    prompts = [e for e in meeting["events"] if e["kind"] == "prompt"]

    assert ended.status_code == 200
    assert meeting["status"] == "done"
    assert [(s["speaker"], s["text"]) for s in heard] == [
        (s.speaker, s.text) for s in K109.content.segments
    ]
    assert [s["segment_id"] for s in heard] == [f"s{i}" for i in range(1, len(heard) + 1)]
    assert len({s["speaker_id"] for s in heard}) == len({s["speaker"] for s in heard})
    assert len(prompts) == 1
    assert prompts[0]["data"]["voice_ok"] is True


async def test_a_pause_checks_a_proposal_without_waiting_for_more_lines(tmp_path: Path) -> None:
    models = script("T2", ["R2.3"], proposer="Maya Chen", runs=1)
    quoted = DetectedAction(candidate_action=TICKET, quote="file a ticket for the stuck PDF job")
    with_detector(models, [], default=structured(DetectorOutput(actions=[quoted])))
    services = await make_services(models)
    services.meetings.pause_seconds = 0.05
    app = create_app(services, settings(), frontend_dist=tmp_path)

    async for client in open_client(app):
        started = await client.post("/api/meetings/live", json={"evidence_case_id": "K-109"})
        meeting_id = started.json()["meeting_id"]
        await push(client, meeting_id, "Maya Chen", "Let's file a ticket for the stuck PDF job.")

        # One line, then silence: the pause alone triggers the check; the meeting is still on.
        detected = await wait_for_event(client, meeting_id, "detected")
        status = (await client.get(f"/api/meetings/{meeting_id}")).json()["status"]
        await client.post(f"/api/meetings/{meeting_id}/end")
        meeting = await wait_for_meeting(client, meeting_id)

    assert detected[0]["data"]["action"] == TICKET
    assert status == "running"
    # Later quiet spells with nothing new heard don't check again.
    assert [e["kind"] for e in meeting["events"]].count("detected") == 1


async def test_live_meeting_uses_the_fixture_roster_but_todays_date(
    live_client: httpx.AsyncClient,
) -> None:
    started = await live_client.post("/api/meetings/live", json={"evidence_case_id": "K-109"})
    meeting_id = started.json()["meeting_id"]

    for segment in K109.content.segments:
        await push(live_client, meeting_id, segment.speaker, segment.text)

    await live_client.post(f"/api/meetings/{meeting_id}/end")
    meeting = await wait_for_meeting(live_client, meeting_id)
    case_id = next(e for e in meeting["events"] if e["kind"] == "detected")["data"]["case_id"]
    content = (await live_client.get(f"/api/cases/{case_id}")).json()["case"]["content"]

    assert content["evidence"] == K109.content.evidence
    assert content["meeting_id"] == f"LIVE-{meeting_id}"
    assert content["meeting_type"] == "live"
    assert content["meeting_date"] != str(K109.content.meeting_date)


async def test_live_meeting_needs_a_known_fixture(live_client: httpx.AsyncClient) -> None:
    response = await live_client.post("/api/meetings/live", json={"evidence_case_id": "K-999"})

    assert response.status_code == 404


async def test_lines_go_only_to_a_live_meeting_that_has_not_ended(
    live_client: httpx.AsyncClient,
) -> None:
    unknown = await push(live_client, "nope", "Maya Chen", "hello")
    replay = await live_client.post("/api/meetings", json={"case_id": "K-109", "delay_seconds": 30})
    on_replay = await push(live_client, replay.json()["meeting_id"], "Maya Chen", "hello")
    live = (await live_client.post("/api/meetings/live", json={"evidence_case_id": "K-109"})).json()
    blank = await push(live_client, live["meeting_id"], "Maya Chen", "   ")
    await live_client.post(f"/api/meetings/{live['meeting_id']}/end")
    late = await push(live_client, live["meeting_id"], "Maya Chen", "one more thing")
    ended_twice = await live_client.post(f"/api/meetings/{live['meeting_id']}/end")

    assert unknown.status_code == 404
    assert on_replay.status_code == 409
    assert blank.status_code == 422
    assert late.status_code == 409
    assert ended_twice.status_code == 409


async def test_a_live_meeting_with_nothing_said_just_ends(live_client: httpx.AsyncClient) -> None:
    started = await live_client.post("/api/meetings/live", json={"evidence_case_id": "K-109"})
    meeting_id = started.json()["meeting_id"]

    await live_client.post(f"/api/meetings/{meeting_id}/end")
    meeting = await wait_for_meeting(live_client, meeting_id)

    assert meeting["status"] == "done"
    assert [e["kind"] for e in meeting["events"]] == ["done"]


async def wait_for_event(client: httpx.AsyncClient, meeting_id: str, kind: str) -> list[dict]:
    for _ in range(300):
        events = (await client.get(f"/api/meetings/{meeting_id}")).json()["events"]
        found = [e for e in events if e["kind"] == kind]

        if found:
            return found

        await asyncio.sleep(0.01)

    raise AssertionError(f"no {kind} event")


PEOPLE = [
    {"name": "Maya Chen", "role": "engineer"},
    {"name": "Tom Reyes", "role": "product manager"},
]
LINES = [
    ("Maya Chen", "The invoice PDF job is stuck in running."),
    ("Maya Chen", "The invoice PDF job is stuck in running."),
    ("Tom Reyes", "Let's file a ticket for it."),
]


@pytest.fixture
async def board_client(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    again = "File another defect ticket for the invoice PDF job stuck in running"
    models = script("T2", ["R2.3"], proposer="Maya Chen", runs=2)
    with_detector(
        models,
        [
            DETECTED,
            structured(
                DetectorOutput(
                    actions=[DetectedAction(candidate_action=again, quote="file a ticket")]
                )
            ),
        ],
        default=NOTHING,
    )
    app = create_app(await make_services(models), settings(), frontend_dist=tmp_path)

    async for client in open_client(app):
        yield client


async def first_proposal(client: httpx.AsyncClient) -> tuple[str, dict]:
    """Start a blank-board meeting that Tom joins late, talk, and wait for the first prompt."""
    started = await client.post("/api/meetings/live", json={"participants": PEOPLE[:1]})
    meeting_id = started.json()["meeting_id"]

    assert started.status_code == 201
    assert (await client.get(f"/api/meetings/{meeting_id}/board")).json() == []

    joined = await client.put(f"/api/meetings/{meeting_id}/participants", json=PEOPLE)

    assert joined.status_code == 200

    for speaker, text in LINES:
        await push(client, meeting_id, speaker, text)

    return meeting_id, (await wait_for_event(client, meeting_id, "prompt"))[0]["data"]


async def test_a_blank_board_case_has_no_tickets_and_everyone_present(
    board_client: httpx.AsyncClient,
) -> None:
    _, prompt = await first_proposal(board_client)
    case = (await board_client.get(f"/api/cases/{prompt['case_id']}")).json()["case"]
    evidence = case["content"]["evidence"]

    assert evidence["tickets"] == []
    assert {p["name"]: p["role"] for p in evidence["roster"].values()} == {
        "Maya Chen": "engineer",
        "Tom Reyes": "product manager",
    }
    assert "(0 open tickets)" in evidence["duplicate_search"]


async def test_an_approved_ticket_goes_on_the_board_and_into_later_evidence(
    board_client: httpx.AsyncClient,
) -> None:
    meeting_id, prompt = await first_proposal(board_client)
    approved = await board_client.post(
        f"/api/evaluations/{prompt['evaluation_id']}/reviewer-decision",
        json={"decision": "approve", "reviewer": "Priya Nair"},
    )
    board = (await board_client.get(f"/api/meetings/{meeting_id}/board")).json()

    assert approved.status_code == 201
    assert len(board) == 1
    assert board[0]["id"].startswith("TCK-")
    assert board[0]["status"] == "open"

    for speaker, text in LINES:
        await push(board_client, meeting_id, speaker, text)

    await board_client.post(f"/api/meetings/{meeting_id}/end")
    meeting = await wait_for_meeting(board_client, meeting_id)
    detected = [e["data"] for e in meeting["events"] if e["kind"] == "detected"]
    second = (await board_client.get(f"/api/cases/{detected[1]['case_id']}")).json()["case"]

    # The second proposal sees the ticket the first one filed, as a possible duplicate.
    assert second["content"]["evidence"]["tickets"] == board
    assert "(1 open ticket)" in second["content"]["evidence"]["duplicate_search"]


async def test_an_unknown_meeting_has_no_board(live_client: httpx.AsyncClient) -> None:
    assert (await live_client.get("/api/meetings/nope/board")).status_code == 404


def test_board_search_names_tickets_that_share_words_with_the_action() -> None:
    ticket = Ticket(
        id="TCK-4", title="Invoice PDF job stuck", description="", filed_by_approval_of="Dev Patel"
    )
    heard = [Segment(segment_id="s1", speaker_id="maya-chen", speaker="Maya Chen", text="hi")]

    evidence = board_evidence([], heard, [ticket], "File a ticket: invoice PDF job hangs")

    assert "1 possible matches: TCK-4" in str(evidence["duplicate_search"])


def test_the_roster_uses_declared_roles_and_marks_unknown_speakers() -> None:
    people = [
        Participant(name="Maya Chen", role="engineer", owns="billing"),
        Participant(name="Priya Nair", role="designer"),
    ]
    heard = [
        Segment(segment_id="s1", speaker_id="maya-chen", speaker="Maya Chen", text="hi"),
        Segment(segment_id="s2", speaker_id="sam", speaker="Sam", text="hello"),
    ]

    assert roster_of(people, heard) == {
        "maya-chen": {
            "name": "Maya Chen",
            "role": "engineer",
            "component": "billing",
            "owner_of": "billing",
        },
        "priya-nair": {
            "name": "Priya Nair",
            "role": "designer",
            "component": None,
            "owner_of": None,
        },
        "sam": {"name": "Sam", "role": "not recorded"},
    }


async def test_participants_change_only_on_an_open_live_meeting(
    live_client: httpx.AsyncClient,
) -> None:
    people = [{"name": "Maya Chen", "role": "engineer"}]
    unknown = await live_client.put("/api/meetings/nope/participants", json=people)
    replay = await live_client.post("/api/meetings", json={"case_id": "K-109", "delay_seconds": 30})
    on_replay = await live_client.put(
        f"/api/meetings/{replay.json()['meeting_id']}/participants", json=people
    )
    live = (await live_client.post("/api/meetings/live", json={})).json()
    bad_role = await live_client.put(
        f"/api/meetings/{live['meeting_id']}/participants",
        json=[{"name": "Maya Chen", "role": "wizard"}],
    )

    assert unknown.status_code == 404
    assert on_replay.status_code == 409
    assert bad_role.status_code == 422


async def test_the_meeting_room_lets_only_an_eligible_person_decide(tmp_path: Path) -> None:
    models = script("T2", ["R2.3"], proposer="Maya Chen", runs=1)
    with_detector(models, [DETECTED], default=NOTHING)
    app = create_app(await make_services(models), settings(), frontend_dist=tmp_path)
    people = [
        {"name": "Maya Chen", "role": "engineer"},
        {"name": "Priya Nair", "role": "designer"},
        {"name": "Tom Reyes", "role": "engineer"},
    ]

    async for client in open_client(app):
        started = await client.post("/api/meetings/live", json={"participants": people})
        meeting_id = started.json()["meeting_id"]

        for speaker in ("Maya Chen", "Maya Chen", "Tom Reyes"):
            await push(client, meeting_id, speaker, "The invoice PDF job is stuck.")

        prompt = (await wait_for_event(client, meeting_id, "prompt"))[0]["data"]
        base = f"/api/meetings/{meeting_id}/runs/{prompt['evaluation_id']}"
        approvers = (await client.get(f"{base}/approvers")).json()

        proposer, designer, engineer = [
            await client.post(
                f"{base}/decision", json={"decision": "approve", "reviewer": reviewer}
            )
            for reviewer in ("Maya Chen", "Priya Nair", "Tom Reyes")
        ]
        elsewhere = await client.get(f"/api/meetings/nope/runs/{prompt['evaluation_id']}/approvers")

        assert approvers["names"] == ["Tom Reyes"]
        assert approvers["rule"] == "an engineer who is not a proposer"
        assert proposer.status_code == 409
        assert designer.status_code == 409
        assert "an engineer" in designer.json()["detail"]
        assert engineer.status_code == 201
        assert elsewhere.status_code == 404


async def test_a_meeting_reject_without_an_outcome_declines(tmp_path: Path) -> None:
    models = script("T2", ["R2.3"], proposer="Maya Chen", runs=1)
    with_detector(models, [DETECTED], default=NOTHING)
    app = create_app(await make_services(models), settings(), frontend_dist=tmp_path)
    people = [{"name": "Maya Chen", "role": "engineer"}, {"name": "Tom Reyes", "role": "engineer"}]

    async for client in open_client(app):
        started = await client.post("/api/meetings/live", json={"participants": people})
        meeting_id = started.json()["meeting_id"]

        for speaker in ("Maya Chen", "Maya Chen", "Tom Reyes"):
            await push(client, meeting_id, speaker, "The invoice PDF job is stuck.")

        prompt = (await wait_for_event(client, meeting_id, "prompt"))[0]["data"]
        declined = await client.post(
            f"/api/meetings/{meeting_id}/runs/{prompt['evaluation_id']}/decision",
            json={"decision": "reject", "reviewer": "Tom Reyes", "note": "owner unclear"},
        )
        run = (await client.get(f"/api/runs/{prompt['evaluation_id']}")).json()

        assert declined.status_code == 201
        assert run["evaluation"]["review_status"] == "rejected"
        assert run["reviews"][0]["outcome"] is None
        assert run["actions"] == []


async def test_a_stuck_detector_does_not_hold_up_the_transcript(
    live_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = asyncio.Event()

    async def rate_limited(models, segments, known):
        await release.wait()  # e.g. a model retrying 429s
        return []

    monkeypatch.setattr("kangaroo.live.meetings.detect_actions", rate_limited)
    started = await live_client.post("/api/meetings/live", json={})
    meeting_id = started.json()["meeting_id"]

    for index in range(5):
        await push(live_client, meeting_id, "Maya Chen", f"line {index}")

    for _ in range(100):
        events = (await live_client.get(f"/api/meetings/{meeting_id}")).json()["events"]

        if len([e for e in events if e["kind"] == "segment"]) == 5:
            break

        await asyncio.sleep(0.01)
    else:
        raise AssertionError("lines waited for the detector")

    release.set()
    await live_client.post(f"/api/meetings/{meeting_id}/end")

    assert (await wait_for_meeting(live_client, meeting_id))["status"] == "done"
