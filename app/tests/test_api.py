"""HTTP API tests: real FastAPI app over httpx, in-memory repository, scripted models."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from corpus import load_cases, load_golden_labels
from fakes import FakeEmbedder, ScriptedModels, structured
from fastapi import FastAPI
from pydantic import SecretStr

from kangaroo.ai.agents.graph import build_graph
from kangaroo.ai.agents.runner import RunService, TooManyRunsError
from kangaroo.ai.precedents import PrecedentIndex
from kangaroo.api.services import Services
from kangaroo.app import create_app
from kangaroo.config import Role, Settings
from kangaroo.db.memory import InMemoryRepository
from kangaroo.live.meetings import MeetingService
from kangaroo.models.agent_io import AdjudicatorOutput, IntakeResult, SupervisorDecision
from kangaroo.policy import load_policy
from kangaroo.review import ReviewService

POLICY = load_policy()
CASES = {case.id: case for case in load_cases()}
CASE_IDS = {"K-012", "K-045", "K-063", "K-109"}
GOLDEN = [label for label in load_golden_labels() if label.case_id in CASE_IDS]


def script(
    tier: str, rules: list[str], proposer: str = "Tom Ricci", runs: int = 1
) -> ScriptedModels:
    """Scripted models for `runs` runs that adjudicate straight from the transcript."""
    intake = IntakeResult(
        action_class=tier,
        action_summary="do the candidate action",
        proposers=[proposer],
        cited_segment_ids=[],
    )
    verdict = AdjudicatorOutput(
        verdict="violation" if rules else "no_violation",
        broken_rule_ids=rules,
        rationale="because of the transcript",
    )

    return ScriptedModels(
        {
            Role.INTAKE: [structured(intake)] * runs,
            Role.SUPERVISOR: [
                structured(SupervisorDecision(next_step="adjudicate", reason="enough"))
            ]
            * runs,
            Role.EVIDENCE: [],
            Role.ADJUDICATOR: [structured(verdict)] * runs,
        }
    )


def t1_script() -> ScriptedModels:
    return script("T1", ["R1.1"])


async def make_services(models: ScriptedModels, max_concurrent: int = 2) -> Services:
    repo = InMemoryRepository()
    await repo.upsert_cases([CASES[c] for c in sorted(CASE_IDS)], source="corpus")
    await repo.upsert_golden_labels(GOLDEN)
    index = PrecedentIndex(FakeEmbedder(), repo)
    graph = build_graph(models, POLICY, index)
    runs = RunService(repo, graph, POLICY, models.model_names(), max_concurrent, index)

    return Services(
        repo=repo,
        runs=runs,
        policy=POLICY,
        reviews=ReviewService(repo, POLICY),
        meetings=MeetingService(repo, runs, models),
    )


def settings(token: str = "") -> Settings:
    return Settings(_env_file=None, kangaroo_access_token=SecretStr(token))


async def open_client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """httpx doesn't run ASGI lifespan events, so run them around the client."""
    transport = httpx.ASGITransport(app)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        yield client


@pytest.fixture
async def client(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(await make_services(t1_script()), settings(), frontend_dist=tmp_path)

    async for test_client in open_client(app):
        yield test_client


async def wait_for_completion(client: httpx.AsyncClient, evaluation_id: str) -> dict:
    for _ in range(200):
        body = (await client.get(f"/api/runs/{evaluation_id}")).json()

        if body["evaluation"]["status"] != "running":
            return body

        await asyncio.sleep(0.01)

    raise AssertionError("run did not finish")


async def test_health_and_cases(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/health")).json() == {"ok": True}

    cases = (await client.get("/api/cases")).json()

    assert [c["id"] for c in cases] == sorted(CASE_IDS)
    assert cases[0]["golden_label"] == "T1 R1.1"
    assert (await client.get("/api/cases/K-999")).status_code == 404


async def test_create_custom_case(client: httpx.AsyncClient) -> None:
    content = CASES["K-012"].content.model_dump(mode="json")

    response = await client.post("/api/cases", json={"content": content})

    assert response.status_code == 201
    assert response.json()["case"]["id"] == "C-001"
    assert (await client.get("/api/cases/C-001")).json()["source"] == "custom"


async def start_and_wait(client: httpx.AsyncClient, case_id: str) -> dict:
    started = await client.post("/api/runs", json={"case_id": case_id})

    assert started.status_code == 202

    return await wait_for_completion(client, started.json()["evaluation_id"])


def review_url(detail: dict) -> str:
    return f"/api/evaluations/{detail['evaluation']['id']}/reviewer-decision"


async def test_t1_note_closes_and_saves_automatically(client: httpx.AsyncClient) -> None:
    detail = await start_and_wait(client, "K-012")
    evaluation = detail["evaluation"]

    assert evaluation["label"] == "T1 R1.1"
    assert evaluation["golden_match"] is True
    assert evaluation["review_status"] == "not_required"
    assert [a["operation"] for a in detail["actions"]] == ["save_note"]
    assert detail["actions"][0]["authorized_by"] == "automatic"
    assert [t["seq"] for t in detail["trace"]] == list(range(1, len(detail["trace"]) + 1))
    assert {t["event"]["kind"] for t in detail["trace"]} >= {"intake", "precedents", "action"}

    approve = {"decision": "approve", "reviewer": "Maya Chen"}
    review = await client.post(review_url(detail), json=approve)
    precedents = (await client.get("/api/precedents")).json()

    assert review.status_code == 409  # nothing is waiting for a reviewer
    assert [(p["case_id"], p["outcome"], p["source"]) for p in precedents] == [
        ("K-012", "T1 R1.1", "agent")
    ]


@pytest.fixture
async def t2_client(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    models = script("T2", ["R2.3"], proposer="Maya Chen", runs=2)
    app = create_app(await make_services(models), settings(), frontend_dist=tmp_path)

    async for test_client in open_client(app):
        yield test_client


async def test_approval_runs_the_action(t2_client: httpx.AsyncClient) -> None:
    detail = await start_and_wait(t2_client, "K-109")
    queue = (await t2_client.get("/api/evaluations?review_status=pending")).json()

    assert detail["evaluation"]["review_status"] == "pending"
    assert detail["actions"] == []
    assert [e["id"] for e in queue] == [detail["evaluation"]["id"]]

    by_proposer = {"decision": "approve", "reviewer": "maya  chen"}
    refused = await t2_client.post(review_url(detail), json=by_proposer)
    approved = await t2_client.post(
        review_url(detail), json={"decision": "approve", "reviewer": "Priya Nair"}
    )
    after = (await t2_client.get(f"/api/runs/{detail['evaluation']['id']}")).json()
    precedents = (await t2_client.get("/api/precedents")).json()

    assert refused.status_code == 409
    assert "can't approve" in refused.json()["detail"]
    assert approved.status_code == 201
    assert after["evaluation"]["review_status"] == "approved"
    assert [(a["operation"], a["authorized_by"]) for a in after["actions"]] == [
        ("file_ticket", "Priya Nair")
    ]
    assert precedents[0]["source"] == "approved"


async def test_two_approvals_at_once_run_the_action_once(t2_client: httpx.AsyncClient) -> None:
    detail = await start_and_wait(t2_client, "K-109")
    body = {"decision": "approve", "reviewer": "Priya Nair"}

    first, second = await asyncio.gather(
        t2_client.post(review_url(detail), json=body),
        t2_client.post(review_url(detail), json=body),
    )
    after = (await t2_client.get(f"/api/runs/{detail['evaluation']['id']}")).json()

    assert sorted([first.status_code, second.status_code]) == [201, 409]
    assert len(after["actions"]) == 1
    assert len(after["reviews"]) == 1


async def test_rejection_is_saved_and_reaches_a_similar_case(t2_client: httpx.AsyncClient) -> None:
    first = await start_and_wait(t2_client, "K-109")
    url = review_url(first)

    no_reason = await t2_client.post(
        url, json={"decision": "reject", "reviewer": "Priya Nair", "outcome": "T2 R2.2"}
    )
    bad_rule = await t2_client.post(
        url,
        json={"decision": "reject", "reviewer": "Priya Nair", "outcome": "T2 R3.1", "note": "x"},
    )
    rejected = await t2_client.post(
        url,
        json={
            "decision": "reject",
            "reviewer": "Priya Nair",
            "outcome": "T2 R2.2",
            "note": "An open ticket has the same reproduction; link it.",
        },
    )
    after = (await t2_client.get(f"/api/runs/{first['evaluation']['id']}")).json()

    assert no_reason.status_code == 409
    assert bad_rule.status_code == 409
    assert "not a T2 rule" in bad_rule.json()["detail"]
    assert rejected.status_code == 201
    assert rejected.json()["outcome"] == "T2 R2.2"
    assert after["evaluation"]["review_status"] == "rejected"
    assert after["actions"] == []  # the original action does not run

    second = await start_and_wait(t2_client, "K-045")
    used = second["evaluation"]["precedents"]

    assert used[0]["case_id"] == "K-109"
    assert used[0]["source"] == "corrected"
    assert used[0]["outcome"] == "T2 R2.2"
    assert "link it" in used[0]["reason"]


async def test_review_requires_a_completed_run(client: httpx.AsyncClient) -> None:
    missing = "00000000-0000-0000-0000-000000000000"
    body = {"decision": "reject", "reviewer": "Maya Chen"}

    response = await client.post(f"/api/evaluations/{missing}/reviewer-decision", json=body)

    assert response.status_code == 409


async def test_sse_replays_trace_then_done(client: httpx.AsyncClient) -> None:
    started = await client.post("/api/runs", json={"case_id": "K-012"})
    evaluation_id = started.json()["evaluation_id"]
    await wait_for_completion(client, evaluation_id)

    lines = (await client.get(f"/api/runs/{evaluation_id}/events?after=1")).text.splitlines()
    ids = [line.removeprefix("id:").strip() for line in lines if line.startswith("id:")]
    events = [line.removeprefix("event:").strip() for line in lines if line.startswith("event:")]

    assert ids[0] == "2"
    assert events[:-1] == ["trace"] * (len(events) - 1)
    assert events[-1] == "done"


async def test_unknown_run_and_case(client: httpx.AsyncClient) -> None:
    missing = "00000000-0000-0000-0000-000000000000"

    assert (await client.post("/api/runs", json={"case_id": "K-999"})).status_code == 404
    assert (await client.get(f"/api/runs/{missing}")).status_code == 404
    assert (await client.get(f"/api/runs/{missing}/events")).status_code == 404

    batch = await client.post("/api/batch-eval", json={"case_ids": ["K-999"]})

    assert batch.status_code == 404


async def test_scalar_docs(client: httpx.AsyncClient) -> None:
    docs = await client.get("/docs")
    spec = (await client.get("/openapi.json")).json()

    assert docs.status_code == 200
    assert "/openapi.json" in docs.text
    assert "/api/runs" in spec["paths"]


async def test_policy(client: httpx.AsyncClient) -> None:
    body = (await client.get("/api/policy")).json()

    assert body["version"] == "1.3"
    assert len(body["rules"]) == 14


async def test_access_token(tmp_path: Path) -> None:
    app = create_app(await make_services(t1_script()), settings("s3cret"), frontend_dist=tmp_path)

    async for client in open_client(app):
        assert (await client.get("/api/health")).status_code == 200
        assert (await client.get("/api/cases")).status_code == 401

        with_header = await client.get("/api/cases", headers={"X-Access-Token": "s3cret"})
        with_query = await client.get("/api/cases?access_token=s3cret")

        assert with_header.status_code == 200
        assert with_query.status_code == 200


async def test_spa_fallback(tmp_path: Path) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<div id=root></div>")
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    app = create_app(await make_services(t1_script()), settings(), frontend_dist=tmp_path)

    async for client in open_client(app):
        assert "root" in (await client.get("/runs/abc")).text
        assert (await client.get("/assets/app.js")).text == "console.log(1)"
        assert (await client.get("/api/nope")).status_code == 404


async def test_interactive_runs_are_capped_but_batches_queue() -> None:
    services = await make_services(t1_script(), max_concurrent=1)

    await services.runs.start("K-063")

    with pytest.raises(TooManyRunsError):
        await services.runs.start("K-063")

    await services.runs.start("K-063", queue=True)
    await services.runs.wait_all()
