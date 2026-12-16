"""Sandboxes for ticket fixes, after the course's W09b.2 / DADA3 `open_sandbox()`.

Unlike the course's sandboxes, these need a network: the repo is cloned inside, and the
agent installs its dependencies to run the tests. A Daytona sandbox may only reach the
hosts in KANGAROO_SANDBOX_DOMAINS (GitHub and the package registries by default; on Daytona
plans that lock the network, the plan's own rules instead, see network_locked()), lives at
most a little longer than a job may, and is deleted when the job ends, even if it fails.

Architecture
------------
    [fixes/service.py] async with open_sandbox(settings) as box:
        KANGAROO_SANDBOX=daytona --> Daytona().create(ephemeral, domain allow list, TTL)
                                     (refused on Tier 1/2 --> create_daytona() retries without)
                                     --> langchain_daytona.DaytonaSandbox   workdir /home/daytona
        KANGAROO_SANDBOX=docker  --> DockerSandbox (docker CLI)             workdir /workspace
    box.backend: a deepagents BaseSandbox (file tools + execute) for [fixes/agent.py]
    box.run(command)  execute() in a worker thread, so the event loop keeps serving
    box.read(paths)   download_files() in a worker thread
"""

import logging
import shlex
import subprocess
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass

import anyio
from deepagents.backends.protocol import (
    ExecuteResponse,
    FileDownloadResponse,
    FileUploadResponse,
)
from deepagents.backends.sandbox import BaseSandbox

from kangaroo.config import Settings

logger = logging.getLogger(__name__)


@dataclass
class Sandbox:
    backend: BaseSandbox
    # The folder the sandbox's user can write to; the repo is cloned into {workdir}/repo.
    workdir: str

    @property
    def repo_dir(self) -> str:
        return f"{self.workdir}/repo"

    async def run(self, command: str, limit: int = 300) -> ExecuteResponse:
        """Run a shell command; `limit` is the sandbox's own timeout in seconds."""
        return await anyio.to_thread.run_sync(lambda: self.backend.execute(command, timeout=limit))

    async def read(self, paths: list[str]) -> list[FileDownloadResponse]:
        return await anyio.to_thread.run_sync(lambda: self.backend.download_files(paths))


type SandboxOpener = Callable[[], AbstractAsyncContextManager[Sandbox]]


def sandbox_opener(settings: Settings) -> SandboxOpener:
    def opener() -> AbstractAsyncContextManager[Sandbox]:
        if settings.kangaroo_sandbox == "docker":
            return _docker(settings)
        return _daytona(settings)

    return opener


def network_locked(error: Exception) -> bool:
    """Daytona refused the allow list: Tier 1 and 2 orgs keep their plan's network rules.

    Those rules still let a sandbox reach GitHub and the package registries (Daytona's
    "essential services"), which is all a fix needs.
    """
    message = str(error).lower()

    return "cannot be overridden" in message or "domainallowlist" in message


async def create_daytona[T](create: Callable[[str | None], T], domains: str | None) -> T:
    """Create a sandbox with the allow list, or without it if the Daytona plan refuses it."""
    try:
        return await anyio.to_thread.run_sync(lambda: create(domains))
    except Exception as error:
        if domains is None or not network_locked(error):
            raise

    logger.warning(
        "daytona refused KANGAROO_SANDBOX_DOMAINS (its plan restricts the network): "
        "using the plan's network rules; set KANGAROO_SANDBOX_DOMAINS= to skip this retry"
    )

    return await anyio.to_thread.run_sync(lambda: create(None))


@asynccontextmanager
async def _daytona(settings: Settings) -> AsyncIterator[Sandbox]:
    from daytona import CreateSandboxFromSnapshotParams, Daytona, DaytonaConfig
    from langchain_daytona import DaytonaSandbox

    client = Daytona(
        DaytonaConfig(
            api_key=settings.daytona_api_key.get_secret_value().strip(),
            api_url=settings.daytona_api_url.strip() or None,
            target=settings.daytona_target.strip() or None,
        )
    )
    domains = settings.kangaroo_sandbox_domains.strip()

    def params(allow_list: str | None) -> CreateSandboxFromSnapshotParams:
        return CreateSandboxFromSnapshotParams(
            language="python",
            ephemeral=True,
            # A backstop in case this process dies before it deletes the sandbox.
            ttl_minutes=settings.kangaroo_fix_timeout_minutes + 15,
            domain_allow_list=allow_list,
            labels={"app": "kangaroo", "purpose": "ticket-fix"},
        )

    remote = await create_daytona(
        lambda allow_list: client.create(params(allow_list), timeout=180), domains or None
    )
    logger.info("daytona sandbox %s started", remote.id)

    try:
        yield Sandbox(DaytonaSandbox(sandbox=remote, timeout=300), "/home/daytona")
    finally:
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(remote.delete)
        logger.info("daytona sandbox %s deleted", remote.id)


@asynccontextmanager
async def _docker(settings: Settings) -> AsyncIterator[Sandbox]:
    image = settings.kangaroo_sandbox_image
    box = await anyio.to_thread.run_sync(lambda: DockerSandbox(image=image, network=True))

    try:
        yield Sandbox(box, "/workspace")
    finally:
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(box.stop)


class DockerSandbox(BaseSandbox):
    """A fresh container per sandbox, limited in memory and CPU, removed on stop().

    The course's DADA3 DockerSandbox: BaseSandbox builds every file tool (ls, read_file,
    write_file, edit_file, glob, grep) on these four methods.
    """

    def __init__(
        self,
        image: str = "python:3.12",
        network: bool = False,
        memory: str = "2g",
        cpus: str = "2",
        timeout: int = 300,
    ) -> None:
        args = ["docker", "run", "--detach", "--rm", "--memory", memory, "--cpus", cpus]
        args += ["--workdir", "/workspace", "--label", "app=kangaroo"]

        if not network:
            args += ["--network", "none"]

        result = subprocess.run(
            [*args, image, "sleep", "infinity"], capture_output=True, text=True, check=False
        )

        if result.returncode != 0:
            raise RuntimeError(f"Couldn't start a container. Is Docker running?\n{result.stderr}")

        self._id = result.stdout.strip()
        self.timeout = timeout

    @property
    def id(self) -> str:
        return self._id

    def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
        limit = timeout or self.timeout

        try:
            result = subprocess.run(
                ["docker", "exec", self._id, "sh", "-c", command],
                capture_output=True,
                text=True,
                timeout=limit,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return ExecuteResponse(output=f"Command timed out after {limit} s.", exit_code=124)

        output = result.stdout + ("\n" + result.stderr if result.stderr else "")

        return ExecuteResponse(output=output, exit_code=result.returncode)

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        responses = []

        for path, content in files:
            quoted = shlex.quote(path)
            result = subprocess.run(
                [
                    "docker",
                    "exec",
                    "-i",
                    self._id,
                    "sh",
                    "-c",
                    f'mkdir -p "$(dirname {quoted})" && cat > {quoted}',
                ],
                input=content,
                capture_output=True,
                check=False,
            )
            error = None if result.returncode == 0 else "permission_denied"
            responses.append(FileUploadResponse(path=path, error=error))

        return responses

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        responses = []

        for path in paths:
            result = subprocess.run(
                ["docker", "exec", self._id, "cat", path], capture_output=True, check=False
            )

            if result.returncode == 0:
                responses.append(FileDownloadResponse(path=path, content=result.stdout, error=None))
            else:
                responses.append(
                    FileDownloadResponse(path=path, content=None, error="file_not_found")
                )

        return responses

    def stop(self) -> None:
        subprocess.run(["docker", "rm", "--force", self._id], capture_output=True, check=False)
