"""FixService: runs the fixer on filed tickets in the background and records each step.

Architecture
------------
    [review.py] approve() --> on_ticket = FixService.ticket_filed(record)   FILE_TICKET only
    [api/routes/fixes.py] POST /api/tickets/{id}/fix --> FixService.start(force=True)
    [app.py] startup --> recover()      shutdown --> shutdown()

    start() --> repo.create_fix_job("queued") --> _spawn() --(asyncio task)--> _work()
    _work()  (waits for a free slot; any error --> status failed, sandbox deleted)
      +--> _attempt()
             +--> no repo set / not configured --> skipped
             +--> triage() [triage.py] unless forced     not clear --> needs_info
             +--> open_sandbox() [sandbox.py]            within KANGAROO_FIX_TIMEOUT_MINUTES
                    +--> _clone()          a read-only, one-repo, one-hour app token in one
                                           command's header, then gone
                    +--> fixer()           [agent.py] run_fixer   gave up --> failed
                    +--> changed_files()   the working tree against the clone
                    +--> _test()           our run of the agent's test command
             +--> GitHubApp.repo_client(OPEN_PRS).open_draft_pr()  [github.py]  --> pr_opened
                  (a separate write token, minted after the sandbox is gone)
    Every status change: repo.update_fix_job(FixJobChanges) --> the ticket's status pill
"""

import asyncio
import base64
import logging
import shlex
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from langchain_core.language_models import BaseChatModel
from langgraph.errors import GraphRecursionError

from kangaroo.ai.llm import ModelProvider
from kangaroo.config import Role, Settings
from kangaroo.db.records import ActionRecord, FixJobChanges, FixJobRecord, FixStatus
from kangaroo.db.repository import Repository
from kangaroo.fixes.agent import FixerResult, run_fixer
from kangaroo.fixes.github import (
    OPEN_PRS,
    READ_CODE,
    FileChange,
    GitHubApp,
    GitHubError,
    PullRequest,
)
from kangaroo.fixes.repo_settings import RepoSettings, load_repo_settings
from kangaroo.fixes.sandbox import Sandbox, SandboxOpener, sandbox_opener
from kangaroo.fixes.triage import triage
from kangaroo.models.decision import Operation

logger = logging.getLogger(__name__)

type Fixer = Callable[[BaseChatModel, Sandbox, ActionRecord, str], Awaitable[FixerResult]]

# What a PR may hold: enough for a ticket's fix, not a vendored dependency tree.
MAX_CHANGED_FILES = 40
MAX_FILE_BYTES = 1_000_000
# Generated files the agent may leave behind that no fix should commit.
JUNK_PARTS = frozenset(
    {
        "__pycache__",
        ".venv",
        "venv",
        "node_modules",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        ".coverage",
    }
)
JUNK_SUFFIXES = (".pyc", ".pyo", ".egg-info")
TEST_OUTPUT_CHARS = 4000
RESTARTED = "The server restarted while the agent was working on this. Run it again."


class FixInProgressError(RuntimeError):
    """The ticket already has a fix job that isn't finished."""


class FixError(RuntimeError):
    """A step failed in a way the ticket should explain; the message is shown as is."""


@dataclass(frozen=True)
class TestRun:
    command: str
    exit_code: int
    output: str

    @property
    def passed(self) -> bool:
        return self.exit_code == 0


def tail(text: str, chars: int = TEST_OUTPUT_CHARS) -> str:
    return text if len(text) <= chars else "…" + text[-chars:]


def is_junk(path: str) -> bool:
    parts = path.split("/")

    return any(p in JUNK_PARTS for p in parts) or any(p.endswith(JUNK_SUFFIXES) for p in parts)


def parse_raw_diff(output: str) -> list[tuple[str, str, str]]:
    """(status, new mode, path) from `git diff --raw` lines; other output is ignored."""
    entries = []

    for line in output.splitlines():
        if not line.startswith(":") or "\t" not in line:
            continue

        meta, path = line.split("\t", 1)
        fields = meta[1:].split()

        if len(fields) < 5:
            continue

        if path.startswith('"'):
            raise FixError(f"The agent created a file with an unusual name: {path}")

        entries.append((fields[4][0], fields[1], path))

    return entries


async def changed_files(sandbox: Sandbox) -> list[FileChange]:
    """Every file the agent added, changed or deleted, read from the sandbox."""
    repo_dir = shlex.quote(sandbox.repo_dir)
    diff = await sandbox.run(
        f"cd {repo_dir} && git add -A && "
        "git -c core.quotePath=false diff --cached --no-renames --raw HEAD",
        limit=120,
    )

    if diff.exit_code != 0:
        raise FixError(f"Couldn't list the agent's changes: {tail(diff.output, 500)}")

    entries = [e for e in parse_raw_diff(diff.output) if not is_junk(e[2])]

    if len(entries) > MAX_CHANGED_FILES:
        raise FixError(
            f"The agent changed {len(entries)} files; a ticket fix may change at most "
            f"{MAX_CHANGED_FILES}."
        )

    kept = []

    for status, mode, path in entries:
        if status == "D":
            kept.append(FileChange(path, None))
        elif mode in {"100644", "100755"}:
            kept.append(FileChange(path, b"", mode))
        else:
            raise FixError(f"The agent made {path} a link or submodule, which a fix can't.")

    to_read = [c for c in kept if c.content is not None]
    downloads = await sandbox.read([f"{sandbox.repo_dir}/{c.path}" for c in to_read])
    contents = {}

    for change, download in zip(to_read, downloads, strict=True):
        if download.error or download.content is None:
            raise FixError(f"Couldn't read {change.path} from the sandbox ({download.error}).")

        if len(download.content) > MAX_FILE_BYTES:
            raise FixError(f"{change.path} is over {MAX_FILE_BYTES // 1_000_000} MB.")

        contents[change.path] = download.content

    return [
        FileChange(c.path, contents[c.path], c.mode) if c.content is not None else c for c in kept
    ]


def pr_body(ticket: ActionRecord, goal: str, result: FixerResult, test: TestRun | None) -> str:
    if test is None:
        tested = "The agent gave no test command, so nothing was run. Test this change by hand."
    else:
        verdict = "passed" if test.passed else f"**failed** (exit code {test.exit_code})"
        tested = (
            f"`{test.command}` {verdict} in the sandbox, on exactly this diff.\n\n"
            f"<details><summary>Output</summary>\n\n````\n{test.output}\n````\n</details>"
        )

    return f"""Fixes ticket **TCK-{ticket.id}**: {ticket.title}

{result.summary or "(The agent gave no summary.)"}

**Goal, as read from the ticket:** {goal}

### Sandbox test
{tested}

<details><summary>Ticket TCK-{ticket.id}</summary>

{ticket.body}
</details>

---
Opened by Kangaroo's fixer agent for a ticket approved by {ticket.authorized_by}. It stays a \
draft until a person reviews it; Kangaroo never merges."""


def _basic_auth(token: str) -> str:
    return base64.b64encode(f"x-access-token:{token}".encode()).decode()


class FixService:
    def __init__(
        self,
        repo: Repository,
        models: ModelProvider,
        settings: Settings,
        *,
        github: GitHubApp | None = None,
        open_sandbox: SandboxOpener | None = None,
        fixer: Fixer = run_fixer,
        missing: list[str] | None = None,
    ) -> None:
        self.repo = repo
        self.models = models
        self.settings = settings
        self.open_sandbox = open_sandbox or sandbox_opener(settings)
        self.fixer = fixer
        # What the server still needs before the fixer can run (shown on skipped tickets).
        self.missing = settings.fixes_missing if missing is None else missing
        self.github = github or self._app_from(settings)
        # Every installation token minted, so error text that echoes one can be scrubbed.
        self._tokens: set[str] = set()
        self.timeout_seconds = settings.kangaroo_fix_timeout_minutes * 60
        self._slots = asyncio.Semaphore(settings.kangaroo_max_concurrent_fixes)
        self._tasks: set[asyncio.Task[None]] = set()

    def _app_from(self, settings: Settings) -> GitHubApp | None:
        if self.missing:
            return None

        try:
            return GitHubApp(
                settings.github_app_id.strip(),
                settings.github_app_key,
                settings.github_app_slug.strip(),
            )
        except ValueError as error:
            logger.error("ticket fixes off: %s", error)
            self.missing = [*self.missing, "a valid GITHUB_APP_PRIVATE_KEY"]
            return None

    @property
    def model(self) -> BaseChatModel:
        return self.models.for_role(Role.FIXER)

    async def recover(self) -> None:
        """Jobs a previous process left running can't finish: mark them failed."""
        if count := await self.repo.fail_unfinished_fix_jobs(RESTARTED):
            logger.warning("marked %d unfinished fix jobs as failed after a restart", count)

    async def ticket_filed(self, record: ActionRecord) -> FixJobRecord | None:
        """Start the fixer on a newly filed ticket. Other actions are ignored."""
        if record.operation != Operation.FILE_TICKET.value:
            return None

        return await self.start(record)

    async def start(self, ticket: ActionRecord, force: bool = False) -> FixJobRecord:
        """Queue a fix job. `force` skips the clarity check: a person asked for it."""
        latest = await self.repo.latest_fix_job(ticket.id)

        if latest and not latest.finished:
            raise FixInProgressError(f"The agent is already on TCK-{ticket.id}.")

        repo_settings = await load_repo_settings(self.repo)
        job = await self.repo.create_fix_job(
            ticket.id, repo_settings.repo if repo_settings else "", "Waiting for a free agent."
        )
        logger.info("fix job %d queued for ticket TCK-%d", job.id, ticket.id)
        self._spawn(self._work(job.id, ticket, repo_settings, force))

        return job

    def _spawn(self, work: Awaitable[None]) -> None:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def wait_all(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks))

    async def shutdown(self) -> None:
        """Stop jobs in progress; each deletes its sandbox and is marked failed."""
        for task in list(self._tasks):
            task.cancel()

        await asyncio.gather(*list(self._tasks), return_exceptions=True)

        if self.github:
            await self.github.close()

    async def _set(self, job_id: int, status: FixStatus | None = None, **fields: object) -> None:
        changes = FixJobChanges.model_validate({**fields, "status": status} if status else fields)
        await self.repo.update_fix_job(job_id, changes)

    def _scrub(self, text: str) -> str:
        """Text that might echo the clone command, without any token in it."""
        for token in self._tokens:
            text = text.replace(token, "***").replace(_basic_auth(token), "***")

        return text

    async def _work(
        self,
        job_id: int,
        ticket: ActionRecord,
        repo_settings: RepoSettings | None,
        force: bool,
    ) -> None:
        try:
            async with self._slots:
                await self._attempt(job_id, ticket, repo_settings, force)
        except asyncio.CancelledError:
            await self._set(job_id, "failed", message=RESTARTED)
            raise
        except TimeoutError:
            minutes = self.timeout_seconds // 60
            await self._set(
                job_id, "failed", message=f"The agent ran out of time ({minutes} minutes)."
            )
        except GraphRecursionError:
            await self._set(
                job_id, "failed", message="The agent ran out of steps without finishing."
            )
        except (FixError, GitHubError) as error:
            await self._set(job_id, "failed", message=self._scrub(str(error)))
        except Exception as error:
            logger.exception("fix job %d crashed", job_id)
            message = self._scrub(f"{type(error).__name__}: {error}")
            await self._set(job_id, "failed", message=f"Something went wrong: {message}")

    async def _attempt(
        self,
        job_id: int,
        ticket: ActionRecord,
        repo_settings: RepoSettings | None,
        force: bool,
    ) -> None:
        if repo_settings is None:
            await self._set(
                job_id,
                "skipped",
                message="No repository is set. Pick one under your name at the bottom of "
                "the sidebar, then run the agent.",
            )
            return

        if self.missing or self.github is None:
            needed = ", ".join(self.missing) or "the GitHub App"
            await self._set(
                job_id, "skipped", message=f"Ticket fixes aren't set up on the server ({needed})."
            )
            return

        if force:
            goal = f"Do what the ticket describes: {ticket.title}"
        else:
            await self._set(job_id, "triaging", message="Checking the ticket says what to change.")
            clarity = await triage(self.model, ticket)

            if not clarity.clear:
                await self._set(job_id, "needs_info", message=clarity.missing)
                logger.info("fix job %d: ticket TCK-%d is unclear", job_id, ticket.id)
                return

            goal = clarity.goal

        await self._set(job_id, "starting_sandbox", goal=goal, message="Starting a sandbox.")

        async with asyncio.timeout(self.timeout_seconds):
            pull, test = await self._fix_in_sandbox(job_id, ticket, repo_settings, goal)

        failing = "" if test is None or test.passed else " Its tests fail; see the PR."
        await self._set(
            job_id,
            "pr_opened",
            pr_url=pull.url,
            pr_number=pull.number,
            message=f"Opened {'draft ' if pull.draft else ''}PR #{pull.number}.{failing}",
        )
        logger.info("fix job %d opened %s", job_id, pull.url)

    async def _fix_in_sandbox(
        self, job_id: int, ticket: ActionRecord, repo_settings: RepoSettings, goal: str
    ) -> tuple[PullRequest, TestRun | None]:
        assert self.github is not None

        async with self.open_sandbox() as sandbox:
            await self._set(
                job_id,
                "cloning",
                message=f"Cloning {repo_settings.repo} ({repo_settings.base_branch}).",
            )
            base_sha = await self._clone(sandbox, repo_settings)

            await self._set(
                job_id, "investigating", message="The agent is reading the code and fixing it."
            )
            result = await self.fixer(self.model, sandbox, ticket, goal)

            if result.outcome != "submitted":
                raise FixError(f"The agent stopped without a fix: {result.reason}")

            changes = await changed_files(sandbox)

            if not changes:
                raise FixError("The agent finished without changing any files.")

            test = None

            if result.test_command:
                await self._set(job_id, "testing", message=f"Running {result.test_command}"[:300])
                test = await self._test(sandbox, result.test_command)
                await self._set(
                    job_id,
                    test_command=test.command,
                    test_exit_code=test.exit_code,
                    test_output=test.output,
                )

        branch = f"kangaroo/tck-{ticket.id}-fix-{job_id}"
        await self._set(job_id, "opening_pr", branch=branch, message="Opening a draft PR.")
        # Minted only now, with the sandbox gone: the agent never had a token that can write.
        writer = await self.github.repo_client(repo_settings.repo, OPEN_PRS)
        pull = await writer.open_draft_pr(
            repo_settings.repo,
            base_branch=repo_settings.base_branch,
            base_sha=base_sha,
            branch=branch,
            title=f"Fix TCK-{ticket.id}: {ticket.title}"[:250],
            body=pr_body(ticket, goal, result, test),
            message=f"Fix TCK-{ticket.id}: {ticket.title}"[:72] + f"\n\n{result.summary}",
            changes=changes,
        )

        return pull, test

    async def _clone(self, sandbox: Sandbox, repo_settings: RepoSettings) -> str:
        """Clone the base branch; the commit it's at. A read-only token for this one repo,
        valid an hour, is in this command only; it's never written to the sandbox's disk."""
        assert self.github is not None
        token = await self.github.token(repo_settings.repo, READ_CODE)
        self._tokens.add(token)
        auth = shlex.quote(f"http.extraHeader=Authorization: Basic {_basic_auth(token)}")
        url = shlex.quote(f"https://github.com/{repo_settings.repo}.git")
        branch = shlex.quote(repo_settings.base_branch)
        repo_dir = shlex.quote(sandbox.repo_dir)
        clone = await sandbox.run(
            f"git -c {auth} clone --quiet --depth 1 --branch {branch} {url} {repo_dir}",
            limit=300,
        )

        if clone.exit_code != 0:
            raise FixError(
                f"Couldn't clone {repo_settings.repo}: {self._scrub(tail(clone.output, 500))}"
            )

        head = await sandbox.run(f"git -C {repo_dir} rev-parse HEAD", limit=30)
        sha = head.output.strip().splitlines()[-1] if head.output.strip() else ""

        if head.exit_code != 0 or len(sha) != 40:
            raise FixError(f"Couldn't read the cloned commit: {tail(head.output, 300)}")

        return sha

    async def _test(self, sandbox: Sandbox, command: str) -> TestRun:
        run = await sandbox.run(f"cd {shlex.quote(sandbox.repo_dir)} && {command}", limit=600)

        return TestRun(
            command, run.exit_code if run.exit_code is not None else -1, tail(run.output)
        )
