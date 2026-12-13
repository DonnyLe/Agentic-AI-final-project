"""Live meetings: a transcript source, the action detector and the meeting service."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from fakes import ScriptedChatModel, ScriptedModels, structured
from test_api import CASES, make_services, open_client, script, settings

from kangaroo.app import create_app
from kangaroo.config import Role
from kangaroo.live.detector import DetectedAction, DetectorOutput, detect_actions
from kangaroo.live.source import ReplaySource

K109 = CASES["K-109"]
TICKET = "File a defect ticket for the invoice PDF job stuck in running"
DETECTED = structured(DetectorOutput(actions=[DetectedAction(candidate_action=TICKET)]))
NOTHING = structured(DetectorOutput(actions=[]))


async def collect[T](items: AsyncIterator[T]) -> list[T]:
    return [item async for item in items]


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
                        DetectedAction(candidate_action=TICKET.upper() + "."),
                        DetectedAction(candidate_action=other),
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
    assert kinds[-1] == "done"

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
        assert [e["kind"] for e in meeting["events"] if e["kind"] != "segment"] == ["done"]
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
                DetectedAction(candidate_action=TICKET),
                DetectedAction(candidate_action=other),
            ]
        )
    )
    models = script("T2", ["R2.3"], proposer="Maya Chen", runs=2)
    with_detector(models, [], default=both)
    services = await make_services(models)
    real_start = services.runs.start
    calls = 0

    async def flaky_start(case_id: str, queue: bool = False):
        nonlocal calls
        calls += 1

        if calls == 2:
            raise RuntimeError("queue is down")

        return await real_start(case_id, queue=queue)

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
