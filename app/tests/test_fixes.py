"""Ticket fixes: the clarity check, the job's statuses, the sandbox steps and the draft PR.

The sandbox, the agent and GitHub are fakes (GitHub through respx), so nothing leaves
this machine.
"""

import asyncio
import base64
import json
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import jwt
import pytest
import respx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from deepagents.backends.protocol import ExecuteResponse, FileDownloadResponse
from fakes import (
    ScriptedChatModel,
    ScriptedModels,
    make_services,
    open_client,
    script,
    settings,
    start_and_wait,
    structured,
    tool_reply,
)
from langchain_core.messages import AIMessage
from pydantic import SecretStr

from kangaroo.app import create_app
from kangaroo.config import Role, Settings
from kangaroo.db.memory import InMemoryRepository
from kangaroo.db.records import ActionRecord, FixJobChanges, FixStatus
from kangaroo.fixes.agent import FixerResult, fixer_result, run_fixer
from kangaroo.fixes.github import API, GitHubApp
from kangaroo.fixes.repo_settings import (
    RepoSettings,
    RepoSettingsError,
    parse_repo,
    save_repo_settings,
)
from kangaroo.fixes.sandbox import DockerSandbox, Sandbox, create_daytona
from kangaroo.fixes.service import FixInProgressError, FixService, changed_files, parse_raw_diff
from kangaroo.fixes.triage import TicketClarity

APP_ID = "12345"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
).decode()
# Installation tokens the fake GitHub hands out, by the permissions asked for.
READ_TOKEN, WRITE_TOKEN, META_TOKEN = "ghs_read_only", "ghs_can_write", "ghs_metadata"
BASE_SHA = "a" * 40
REPO = "acme/shop"
DIFF = (
    ":100644 100644 1111111 2222222 M\tshop/money.py\n"
    ":000000 100644 0000000 3333333 A\ttests/test_rounding.py\n"
    ":100644 000000 4444444 0000000 D\tshop/old.py\n"
    ":000000 100644 0000000 5555555 A\tshop/__pycache__/money.cpython-312.pyc\n"
)


class RecordingRepository(InMemoryRepository):
    """Keeps every status a fix job passes through."""

    def __init__(self) -> None:
        super().__init__()
        self.statuses: list[FixStatus] = []

    async def update_fix_job(self, job_id: int, changes: FixJobChanges) -> None:
        if changes.status:
            self.statuses.append(changes.status)

        await super().update_fix_job(job_id, changes)


class FakeBackend:
    """Answers the commands FixService runs; anything else is the test command."""

    def __init__(self, test_exit: int = 0, diff: str = DIFF) -> None:
        self.commands: list[str] = []
        self.test_exit = test_exit
        self.diff = diff

    def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
        self.commands.append(command)

        if " clone " in command:
            return ExecuteResponse(output="", exit_code=0)
        if "rev-parse HEAD" in command:
            return ExecuteResponse(output=f"{BASE_SHA}\n", exit_code=0)
        if "git add -A" in command:
            return ExecuteResponse(output=self.diff, exit_code=0)

        return ExecuteResponse(output="2 passed", exit_code=self.test_exit)

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        return [FileDownloadResponse(path=p, content=f"# {p}\n".encode()) for p in paths]


class DockerSandboxStub(DockerSandbox):
    """A BaseSandbox that never starts a container: deepagents only needs the type."""

    def __init__(self) -> None:
        self._id = "stub"
        self.timeout = 1

    def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
        return ExecuteResponse(output="", exit_code=0)


class FakeSandboxes:
    def __init__(self, backend: FakeBackend | None = None) -> None:
        self.backend = backend or FakeBackend()
        self.opened = 0
        self.closed = 0

    @asynccontextmanager
    async def __call__(self) -> AsyncIterator[Sandbox]:
        self.opened += 1

        try:
            yield Sandbox(self.backend, "/work")  # type: ignore[arg-type]
        finally:
            self.closed += 1


def fix_settings() -> Settings:
    return Settings(_env_file=None, kangaroo_sandbox="docker")


def issue_token(request: httpx.Request) -> httpx.Response:
    permissions = json.loads(request.content).get("permissions", {})
    token = {"write": WRITE_TOKEN, "read": READ_TOKEN}.get(permissions.get("contents"), META_TOKEN)

    return httpx.Response(201, json={"token": token, "expires_at": "2026-12-16T13:00:00Z"})


@pytest.fixture(autouse=True)
def github_api() -> Iterator[respx.MockRouter]:
    """A fake GitHub where Kangaroo's app is installed on acme/shop (installation 9)."""
    with respx.mock(base_url=API, assert_all_called=False) as router:
        router.get(f"/repos/{REPO}/installation").respond(json={"id": 9})
        router.post("/app/installations/9/access_tokens").mock(side_effect=issue_token)
        yield router


def app() -> GitHubApp:
    return GitHubApp(APP_ID, PEM, "kangaroo-test", httpx.AsyncClient(base_url=API))


def clarity(clear: bool = True) -> ScriptedModels:
    answer = (
        TicketClarity(clear=True, goal="Totals round to the nearest cent.", missing="")
        if clear
        else TicketClarity(clear=False, goal="", missing="What is wrong with checkout?")
    )

    return ScriptedModels({Role.FIXER: [structured(answer)]})


async def submit(*_: object) -> FixerResult:
    return FixerResult(
        "submitted", summary="Rounded half up.", test_command="python -m pytest tests"
    )


async def give_up(*_: object) -> FixerResult:
    return FixerResult("gave_up", reason="Couldn't find the rounding code.")


def mock_github(router: respx.MockRouter, draft_refused: bool = False) -> dict[str, respx.Route]:
    base = f"/repos/{REPO}"
    routes = {
        "commit": router.get(f"{base}/git/commits/{BASE_SHA}").respond(
            json={"tree": {"sha": "tree0"}}
        ),
        "blob": router.post(f"{base}/git/blobs").respond(json={"sha": "blob1"}),
        "tree": router.post(f"{base}/git/trees").respond(json={"sha": "tree1"}),
        "new_commit": router.post(f"{base}/git/commits").respond(json={"sha": "commit1"}),
        "ref": router.post(f"{base}/git/refs").respond(json={"ref": "x"}),
    }
    created = {"number": 7, "html_url": f"https://github.com/{REPO}/pull/7", "draft": True}

    if draft_refused:
        refused = httpx.Response(
            422,
            json={
                "message": "Validation Failed",
                "errors": ["Draft pull requests are not supported"],
            },
        )
        routes["pull"] = router.post(f"{base}/pulls").mock(
            side_effect=[refused, httpx.Response(201, json={**created, "draft": False})]
        )
    else:
        routes["pull"] = router.post(f"{base}/pulls").respond(201, json=created)

    return routes


async def ticket(repo: InMemoryRepository, title: str = "Totals round down") -> ActionRecord:
    body = "The cart total for 3 x $0.335 shows $1.00; it should round to $1.01."

    return await repo.add_action(uuid.uuid4(), "file_ticket", title, body, "Priya Nair")


async def service(
    repo: InMemoryRepository,
    models: ScriptedModels,
    sandboxes: FakeSandboxes,
    fixer: object = submit,
    with_repo: bool = True,
) -> FixService:
    if with_repo:
        await save_repo_settings(repo, RepoSettings(repo=REPO, base_branch="main"))

    return FixService(
        repo,
        models,
        fix_settings(),
        github=app(),
        open_sandbox=sandboxes,
        fixer=fixer,
        missing=[],
    )


async def test_clear_ticket_opens_a_draft_pr(github_api: respx.MockRouter) -> None:
    routes = mock_github(github_api)
    repo, sandboxes = RecordingRepository(), FakeSandboxes()
    fixes = await service(repo, clarity(), sandboxes)
    filed = await ticket(repo)

    await fixes.ticket_filed(filed)
    await fixes.wait_all()
    job = await repo.latest_fix_job(filed.id)

    assert job is not None
    assert repo.statuses == [
        "triaging",
        "starting_sandbox",
        "cloning",
        "investigating",
        "testing",
        "opening_pr",
        "pr_opened",
    ]
    assert job.pr_url == f"https://github.com/{REPO}/pull/7"
    assert job.goal == "Totals round to the nearest cent."
    assert (job.test_command, job.test_exit_code) == ("python -m pytest tests", 0)
    assert job.branch == f"kangaroo/tck-{filed.id}-fix-{job.id}"
    assert sandboxes.closed == 1

    tree = json.loads(routes["tree"].calls.last.request.content)["tree"]
    pull = json.loads(routes["pull"].calls.last.request.content)

    assert [(e["path"], e["sha"]) for e in tree] == [
        ("shop/money.py", "blob1"),
        ("tests/test_rounding.py", "blob1"),
        ("shop/old.py", None),
    ]
    assert pull["draft"] is True
    assert pull["base"] == "main"
    assert "`python -m pytest tests` passed" in pull["body"]
    assert "Rounded half up." in pull["body"]

    # The sandbox only ever saw a read-only token, in the clone command alone.
    clone = next(c for c in sandboxes.backend.commands if " clone " in c)
    read_header = base64.b64encode(f"x-access-token:{READ_TOKEN}".encode()).decode()
    assert f"http.extraHeader=Authorization: Basic {read_header}" in clone
    assert all("extraHeader" not in c for c in sandboxes.backend.commands if c != clone)
    assert all(WRITE_TOKEN not in c for c in sandboxes.backend.commands)
    # The write token came later, from this process, for the push and the PR.
    assert routes["blob"].calls.last.request.headers["authorization"] == f"Bearer {WRITE_TOKEN}"
    assert routes["pull"].calls.last.request.headers["authorization"] == f"Bearer {WRITE_TOKEN}"

    token_requests = [
        json.loads(call.request.content)
        for call in github_api.calls
        if call.request.url.path.endswith("/access_tokens")
    ]
    assert token_requests == [
        {"repositories": ["shop"], "permissions": {"contents": "read"}},
        {"repositories": ["shop"], "permissions": {"contents": "write", "pull_requests": "write"}},
    ]

    # Token requests are signed as the app with its private key.
    app_call = next(c for c in github_api.calls if c.request.url.path.endswith("/installation"))
    signed = app_call.request.headers["authorization"].removeprefix("Bearer ")
    claims = jwt.decode(signed, KEY.public_key(), algorithms=["RS256"])
    assert claims["iss"] == APP_ID
    assert claims["exp"] - claims["iat"] <= 600


async def test_repo_without_the_app_fails_before_the_agent_runs(
    github_api: respx.MockRouter,
) -> None:
    github_api.get("/repos/acme/other/installation").respond(404, json={"message": "Not Found"})
    repo, sandboxes = RecordingRepository(), FakeSandboxes()
    calls = 0

    async def counting(*_: object) -> FixerResult:
        nonlocal calls
        calls += 1
        return await submit()

    fixes = await service(repo, clarity(), sandboxes, fixer=counting)
    await save_repo_settings(repo, RepoSettings(repo="acme/other", base_branch="main"))
    filed = await ticket(repo)

    await fixes.ticket_filed(filed)
    await fixes.wait_all()
    job = await repo.latest_fix_job(filed.id)

    assert job is not None
    assert job.status == "failed"
    assert "isn't installed on acme/other" in job.message
    assert "github.com/apps/kangaroo-test/installations/new" in job.message
    assert calls == 0
    assert (sandboxes.opened, sandboxes.closed) == (1, 1)


async def test_failing_tests_still_open_a_draft_and_say_so(github_api: respx.MockRouter) -> None:
    routes = mock_github(github_api, draft_refused=True)
    repo = RecordingRepository()
    fixes = await service(repo, clarity(), FakeSandboxes(FakeBackend(test_exit=1)))
    filed = await ticket(repo)

    await fixes.ticket_filed(filed)
    await fixes.wait_all()
    job = await repo.latest_fix_job(filed.id)
    pull = json.loads(routes["pull"].calls.last.request.content)

    assert job is not None
    assert job.status == "pr_opened"
    assert "tests fail" in job.message
    assert pull["title"].startswith("[Draft] Fix TCK-")
    assert "**failed** (exit code 1)" in pull["body"]


async def test_unclear_ticket_needs_info_without_a_sandbox() -> None:
    repo, sandboxes = RecordingRepository(), FakeSandboxes()
    fixes = await service(repo, clarity(clear=False), sandboxes)
    filed = await ticket(repo, title="Checkout is broken")

    await fixes.ticket_filed(filed)
    await fixes.wait_all()
    job = await repo.latest_fix_job(filed.id)

    assert job is not None
    assert repo.statuses == ["triaging", "needs_info"]
    assert job.message == "What is wrong with checkout?"
    assert sandboxes.opened == 0


async def test_needs_info_marking_skips_the_model() -> None:
    repo, sandboxes = RecordingRepository(), FakeSandboxes()
    # No scripted reply: a model call would fail the job instead.
    fixes = await service(repo, ScriptedModels({Role.FIXER: []}), sandboxes)
    filed = await ticket(repo, title="[Needs info] Export misses rows")

    await fixes.ticket_filed(filed)
    await fixes.wait_all()
    job = await repo.latest_fix_job(filed.id)

    assert job is not None
    assert job.status == "needs_info"
    assert "R2.1" in job.message
    assert sandboxes.opened == 0


async def test_no_repository_skips_the_ticket() -> None:
    repo = RecordingRepository()
    fixes = await service(repo, clarity(), FakeSandboxes(), with_repo=False)
    filed = await ticket(repo)

    await fixes.ticket_filed(filed)
    await fixes.wait_all()

    assert repo.statuses == ["skipped"]


async def test_other_actions_are_ignored() -> None:
    repo = RecordingRepository()
    fixes = await service(repo, clarity(), FakeSandboxes())
    note = await repo.add_action(uuid.uuid4(), "save_note", "Note", "Body", "automatic")

    assert await fixes.ticket_filed(note) is None
    assert repo.fix_jobs == []


async def test_agent_giving_up_fails_and_deletes_the_sandbox() -> None:
    repo, sandboxes = RecordingRepository(), FakeSandboxes()
    fixes = await service(repo, clarity(), sandboxes, fixer=give_up)
    filed = await ticket(repo)

    await fixes.ticket_filed(filed)
    await fixes.wait_all()
    job = await repo.latest_fix_job(filed.id)

    assert job is not None
    assert job.status == "failed"
    assert "Couldn't find the rounding code." in job.message
    assert (sandboxes.opened, sandboxes.closed) == (1, 1)


async def test_forced_run_skips_the_check_and_one_job_runs_at_a_time() -> None:
    repo, sandboxes = RecordingRepository(), FakeSandboxes()
    release = asyncio.Event()

    async def slow(*_: object) -> FixerResult:
        await release.wait()
        return await give_up()

    fixes = await service(repo, ScriptedModels({Role.FIXER: []}), sandboxes, fixer=slow)
    filed = await ticket(repo, title="Checkout is broken")

    await fixes.start(filed, force=True)

    with pytest.raises(FixInProgressError):
        await fixes.start(filed, force=True)

    release.set()
    await fixes.wait_all()

    assert "triaging" not in repo.statuses
    assert sandboxes.opened == 1


async def test_shutdown_and_restart_fail_unfinished_jobs() -> None:
    repo = RecordingRepository()
    working, release = asyncio.Event(), asyncio.Event()

    async def stuck(*_: object) -> FixerResult:
        working.set()
        await release.wait()
        return await give_up()

    fixes = await service(repo, clarity(), FakeSandboxes(), fixer=stuck)
    filed = await ticket(repo)
    await fixes.ticket_filed(filed)

    await working.wait()

    await fixes.shutdown()
    left_over = await repo.create_fix_job(filed.id, REPO, "queued by a process that died")
    await fixes.recover()

    assert repo.statuses[-1] == "failed"
    assert (await repo.get_fix_job(left_over.id)).status == "failed"  # type: ignore[union-attr]


async def test_changed_files_skip_junk_and_read_contents() -> None:
    changes = await changed_files(Sandbox(FakeBackend(), "/work"))  # type: ignore[arg-type]

    assert [(c.path, c.content) for c in changes] == [
        ("shop/money.py", b"# /work/repo/shop/money.py\n"),
        ("tests/test_rounding.py", b"# /work/repo/tests/test_rounding.py\n"),
        ("shop/old.py", None),
    ]


def test_parse_raw_diff_ignores_other_output() -> None:
    output = "warning: LF will be replaced\n:100644 100755 1 2 M\tbin/run.sh\n"

    assert parse_raw_diff(output) == [("M", "100755", "bin/run.sh")]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("acme/shop", "acme/shop"),
        ("https://github.com/acme/shop", "acme/shop"),
        ("https://github.com/acme/shop.git", "acme/shop"),
        ("github.com/acme/shop/", "acme/shop"),
        ("git@github.com:acme/shop.git", "acme/shop"),
    ],
)
def test_parse_repo(text: str, expected: str) -> None:
    assert parse_repo(text) == expected


@pytest.mark.parametrize(
    "text", ["shop", "https://gitlab.com/acme/shop", "acme/shop/extra", "../x"]
)
def test_parse_repo_refuses_others(text: str) -> None:
    with pytest.raises(RepoSettingsError):
        parse_repo(text)


def test_fixer_result_reads_the_last_finishing_call() -> None:
    call = {"name": "submit_fix", "args": {"summary": "s", "test_command": "pytest"}, "id": "1"}

    assert fixer_result([AIMessage(content="", tool_calls=[call])]) == FixerResult(
        "submitted", summary="s", test_command="pytest"
    )
    assert fixer_result([AIMessage(content="done")]).outcome == "no_answer"


@pytest.fixture
async def fix_client(tmp_path: Path) -> AsyncIterator[tuple[httpx.AsyncClient, FixService]]:
    """The T2 app (approving files a ticket) with a fix service that isn't set up."""
    services = await make_services(script("T2", ["R2.3"], proposer="Maya Chen"))
    unset = Settings(
        _env_file=None,
        github_app_id="",
        github_app_private_key=SecretStr(""),
        github_app_private_key_file="",
        daytona_api_key=SecretStr(""),
    )
    services.fixes = FixService(services.repo, ScriptedModels({}), unset)
    services.reviews.on_ticket = services.fixes.ticket_filed
    app = create_app(services, settings(), frontend_dist=tmp_path)

    async for client in open_client(app):
        yield client, services.fixes


async def test_approving_a_ticket_starts_a_job(
    fix_client: tuple[httpx.AsyncClient, FixService],
) -> None:
    client, fixes = fix_client
    detail = await start_and_wait(client, "K-109")
    url = f"/api/evaluations/{detail['evaluation']['id']}/reviewer-decision"
    await client.post(url, json={"decision": "approve", "reviewer": "Priya Nair"})
    await fixes.wait_all()
    after = (await client.get(f"/api/runs/{detail['evaluation']['id']}")).json()
    action_id = after["actions"][0]["id"]

    job = (await client.get(f"/api/tickets/{action_id}/fix")).json()
    rerun = await client.post(f"/api/tickets/{action_id}/fix")
    missing = await client.get("/api/tickets/999/fix")

    assert job["status"] == "skipped"
    assert "No repository is set" in job["message"]
    assert rerun.status_code == 202
    assert missing.status_code == 404


async def test_repo_settings_round_trip(
    fix_client: tuple[httpx.AsyncClient, FixService],
) -> None:
    client, _ = fix_client

    empty = (await client.get("/api/settings/repo")).json()
    bad = await client.put("/api/settings/repo", json={"repo": "not a repo"})
    saved = await client.put(
        "/api/settings/repo",
        json={"repo": "https://github.com/acme/shop.git"},
        headers={"x-user-id": "dana"},
    )
    cleared = (await client.delete("/api/settings/repo")).json()

    assert empty == {
        "repo": None,
        "base_branch": None,
        "updated_by": "",
        "missing": ["GITHUB_APP_ID", "GITHUB_APP_PRIVATE_KEY", "DAYTONA_API_KEY"],
        "install_url": None,
    }
    assert bad.status_code == 422
    assert saved.json()["repo"] == "acme/shop"
    assert saved.json()["base_branch"] == "main"
    assert saved.json()["updated_by"] == "dana"
    assert cleared["repo"] is None


async def test_repo_settings_are_checked_as_the_app(
    github_api: respx.MockRouter, fix_client: tuple[httpx.AsyncClient, FixService]
) -> None:
    client, fixes = fix_client
    fixes.github = app()
    info = {"full_name": "Acme/Shop", "default_branch": "trunk", "private": True}
    github_api.get("/repos/acme/shop").respond(json=info)
    github_api.get("/repos/Acme/Shop/branches/trunk").respond(json={"name": "trunk"})
    github_api.get("/repos/acme/readonly/installation").respond(json={"id": 10})
    github_api.post("/app/installations/10/access_tokens").respond(
        422, json={"message": "The permissions requested are not granted to this installation."}
    )
    github_api.get("/repos/acme/gone/installation").respond(404, json={"message": "Not Found"})

    saved = await client.put("/api/settings/repo", json={"repo": "acme/shop"})
    readonly = await client.put("/api/settings/repo", json={"repo": "acme/readonly"})
    gone = await client.put("/api/settings/repo", json={"repo": "acme/gone"})
    view = (await client.get("/api/settings/repo")).json()

    assert (saved.json()["repo"], saved.json()["base_branch"]) == ("Acme/Shop", "trunk")
    assert "can't get contents: write, pull_requests: write" in readonly.json()["detail"]
    assert "isn't installed on acme/gone" in gone.json()["detail"]
    assert view["install_url"] == "https://github.com/apps/kangaroo-test/installations/new"


async def test_repo_choices_list_every_installation(
    github_api: respx.MockRouter, fix_client: tuple[httpx.AsyncClient, FixService]
) -> None:
    client, fixes = fix_client
    none = (await client.get("/api/settings/repo/choices")).json()
    fixes.github = app()
    github_api.get("/app/installations").respond(json=[{"id": 9}])
    listed = github_api.get("/installation/repositories").respond(
        json={"repositories": [{"full_name": "acme/web"}, {"full_name": "Acme/api"}]}
    )

    choices = (await client.get("/api/settings/repo/choices")).json()

    assert none == []
    assert choices == ["Acme/api", "acme/web"]
    assert listed.calls.last.request.headers["authorization"] == f"Bearer {META_TOKEN}"


def test_settings_read_the_app_key_from_a_file_or_escaped_env(tmp_path: Path) -> None:
    key_file = tmp_path / "app.pem"
    key_file.write_text(PEM)
    escaped = PEM.strip().replace("\n", "\\n")

    from_file = Settings(_env_file=None, github_app_private_key_file=str(key_file))
    from_env = Settings(_env_file=None, github_app_private_key=SecretStr(escaped))
    unreadable = Settings(_env_file=None, github_app_private_key_file=str(tmp_path / "nope"))

    assert from_file.github_app_key == PEM.strip()
    assert from_env.github_app_key == PEM.strip()
    assert unreadable.github_app_key == ""


def test_a_bad_key_turns_fixes_off() -> None:
    bad = Settings(
        _env_file=None,
        github_app_id=APP_ID,
        github_app_private_key=SecretStr("not a key"),
        github_app_private_key_file="",
        kangaroo_sandbox="docker",
    )
    fixes = FixService(InMemoryRepository(), ScriptedModels({}), bad)

    assert fixes.github is None
    assert fixes.missing == ["a valid GITHUB_APP_PRIVATE_KEY"]


async def test_the_deep_agent_stops_at_submit_fix() -> None:
    """run_fixer wires the sandbox into a real deep agent; one tool call ends the loop."""
    call = {"name": "submit_fix", "args": {"summary": "Fixed.", "test_command": "pytest"}}
    model = ScriptedChatModel(script=[tool_reply(call["name"], call["args"])])
    repo = InMemoryRepository()
    filed = await ticket(repo)
    sandbox = Sandbox(DockerSandboxStub(), "/work")  # type: ignore[arg-type]

    result = await run_fixer(model, sandbox, filed, "Totals round to the nearest cent.")

    assert result == FixerResult("submitted", summary="Fixed.", test_command="pytest")
    assert len(model.calls) == 1
    assert "TCK-" in model.calls[0][-1].text


LOCKED = (
    "Failed to create sandbox: Network access is restricted and cannot be overridden at the "
    "sandbox level. Remove domainAllowList from the request."
)


class FakeDaytona:
    """client.create(params) in miniature: records each allow list, refuses some."""

    def __init__(self, refuse: str | None = None) -> None:
        self.refuse = refuse
        self.asked: list[str | None] = []

    def __call__(self, allow_list: str | None) -> str:
        self.asked.append(allow_list)

        if self.refuse and allow_list is not None:
            raise RuntimeError(self.refuse)

        return "sandbox"


async def test_daytona_keeps_the_allow_list_when_the_plan_allows_it() -> None:
    daytona = FakeDaytona()

    assert await create_daytona(daytona, "github.com") == "sandbox"
    assert daytona.asked == ["github.com"]


async def test_a_locked_daytona_plan_retries_without_the_allow_list() -> None:
    """Tier 1/2 orgs can't set an allow list; their plan still reaches GitHub and PyPI."""
    daytona = FakeDaytona(refuse=LOCKED)

    assert await create_daytona(daytona, "github.com") == "sandbox"
    assert daytona.asked == ["github.com", None]


async def test_other_daytona_errors_are_not_retried() -> None:
    daytona = FakeDaytona(refuse="Failed to create sandbox: quota exceeded")

    with pytest.raises(RuntimeError, match="quota"):
        await create_daytona(daytona, "github.com")

    assert daytona.asked == ["github.com"]
