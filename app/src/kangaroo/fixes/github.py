"""GitHub access for ticket fixes, through a GitHub App: no personal token anywhere.

The server holds only the app's ID and private key. For each step it asks GitHub for an
installation token: valid one hour, for one repository the app is installed on, with only
the permissions that step needs. The token that clones into the sandbox can only read
code; the one that pushes the branch and opens the PR never goes near the sandbox. The
commit is built through the Git Data API from this process, so nothing the agent leaves
in the sandbox (a git hook, a changed remote) can see the push.

Architecture
------------
    GitHubApp(app_id, private_key)        signs a 9-minute app JWT (RS256) per call
      +--> installation_id(repo)          GET /repos/{repo}/installation   (404: not installed)
      +--> token(repo, permissions)       POST /app/installations/{id}/access_tokens
      |                                   (repositories=[name], permissions narrowed)
      +--> repo_client(repo, permissions) --> GitHub(installation token)
      +--> installed_repos()              every repo of every installation (the repo picker)

    [api/routes/fixes.py] PUT /api/settings/repo --> repo_client(OPEN_PRS).repo_info()
    [fixes/service.py] clone --> token(READ_CODE); PR --> repo_client(OPEN_PRS)
        GitHub.open_draft_pr()
        --> GET  git/commits/{base}      the tree the sandbox cloned
        --> POST git/blobs   (each changed file, base64)
        --> POST git/trees   (base_tree + changes; sha None deletes)
        --> POST git/commits --> POST git/refs (new branch)
        --> POST pulls (draft; a repo whose plan has no drafts gets a "[Draft]" title)
"""

import base64
import time
from dataclasses import dataclass
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

API = "https://api.github.com"
HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}

# The permissions each step asks for; an installation token gets no more than these.
READ_CODE = {"contents": "read"}
OPEN_PRS = {"contents": "write", "pull_requests": "write"}


class GitHubError(RuntimeError):
    """GitHub refused a request; the message is safe to show (it never holds the token)."""

    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class RepoInfo:
    full_name: str
    default_branch: str
    private: bool


@dataclass(frozen=True)
class FileChange:
    path: str
    # None deletes the file.
    content: bytes | None
    mode: str = "100644"


@dataclass(frozen=True)
class PullRequest:
    number: int
    url: str
    draft: bool


async def _request(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    bearer: str,
    json: dict[str, Any] | None = None,
) -> Any:
    headers = {**HEADERS, "Authorization": f"Bearer {bearer}"}
    response = await client.request(method, path, json=json, headers=headers)

    if response.is_success:
        return response.json()

    try:
        detail = response.json().get("message", response.reason_phrase)
        errors = response.json().get("errors") or []
    except ValueError:
        detail, errors = response.reason_phrase, []

    extra = "; ".join(str(e.get("message", e)) if isinstance(e, dict) else str(e) for e in errors)
    suffix = f" ({extra})" if extra else ""
    raise GitHubError(
        f"GitHub {response.status_code} on {path}: {detail}{suffix}", response.status_code
    )


class GitHubApp:
    """Kangaroo's GitHub App: mints short-lived tokens for the repos it's installed on."""

    def __init__(
        self,
        app_id: str,
        private_key: str,
        slug: str = "",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        """Raises ValueError if `private_key` isn't an RSA private key in PEM form."""
        try:
            key = load_pem_private_key(private_key.encode(), password=None)
        except (ValueError, TypeError) as error:
            raise ValueError("GITHUB_APP_PRIVATE_KEY isn't a PEM private key.") from error

        if not isinstance(key, RSAPrivateKey):
            raise ValueError("GITHUB_APP_PRIVATE_KEY isn't an RSA key.")

        self.app_id = app_id
        self.slug = slug
        self._key = key
        self._client = client or httpx.AsyncClient(base_url=API, timeout=30)

    @property
    def install_url(self) -> str | None:
        """Where someone installs the app on a repo (needs the app's slug)."""
        return f"https://github.com/apps/{self.slug}/installations/new" if self.slug else None

    def _jwt(self) -> str:
        """The app's own credential: only good for asking GitHub for installation tokens."""
        now = int(time.time())
        # Backdated a minute for clock drift; GitHub allows at most 10 minutes.
        claims = {"iat": now - 60, "exp": now + 540, "iss": self.app_id}

        return jwt.encode(claims, self._key, algorithm="RS256")

    async def _as_app(self, method: str, path: str, json: dict[str, Any] | None = None) -> Any:
        return await _request(self._client, method, path, self._jwt(), json)

    async def installation_id(self, repo: str) -> int:
        try:
            data = await self._as_app("GET", f"/repos/{repo}/installation")
        except GitHubError as error:
            if error.status == 404:
                where = f" ({self.install_url})" if self.install_url else ""
                raise GitHubError(
                    f"Kangaroo's GitHub App isn't installed on {repo}. Install it on that "
                    f"repository first{where}.",
                    404,
                ) from error
            raise

        return int(data["id"])

    async def token(self, repo: str, permissions: dict[str, str]) -> str:
        """A one-hour token for `repo` alone, with only `permissions`."""
        installation = await self.installation_id(repo)
        body = {"repositories": [repo.split("/", 1)[1]], "permissions": permissions}

        try:
            data = await self._as_app(
                "POST", f"/app/installations/{installation}/access_tokens", body
            )
        except GitHubError as error:
            if error.status == 422:
                wanted = ", ".join(f"{k}: {v}" for k, v in permissions.items())
                raise GitHubError(
                    f"Kangaroo's GitHub App can't get {wanted} on {repo}. Give the app those "
                    "permissions, and accept them on the installation.",
                    422,
                ) from error
            raise

        return str(data["token"])

    async def repo_client(self, repo: str, permissions: dict[str, str]) -> "GitHub":
        return GitHub(await self.token(repo, permissions), self._client)

    async def installed_repos(self) -> list[str]:
        """owner/name of every repository the app is installed on."""
        repos: set[str] = set()

        for installation in await self._as_app("GET", "/app/installations?per_page=100"):
            path = f"/app/installations/{installation['id']}/access_tokens"
            token = (await self._as_app("POST", path, {"permissions": {"metadata": "read"}}))[
                "token"
            ]
            listed = await _request(
                self._client, "GET", "/installation/repositories?per_page=100", token
            )
            repos.update(r["full_name"] for r in listed["repositories"])

        return sorted(repos, key=str.lower)

    async def close(self) -> None:
        await self._client.aclose()


class GitHub:
    """Calls on one repository with one installation token (from GitHubApp.repo_client)."""

    def __init__(self, token: str, client: httpx.AsyncClient) -> None:
        self._client = client
        self._token = token

    async def _call(self, method: str, path: str, json: dict[str, Any] | None = None) -> Any:
        return await _request(self._client, method, path, self._token, json)

    async def repo_info(self, repo: str) -> RepoInfo:
        try:
            data = await self._call("GET", f"/repos/{repo}")
        except GitHubError as error:
            if error.status == 404:
                raise GitHubError(f"GitHub has no repository {repo}.", 404) from error
            raise

        return RepoInfo(
            full_name=data["full_name"],
            default_branch=data["default_branch"],
            private=bool(data.get("private")),
        )

    async def branch_exists(self, repo: str, branch: str) -> bool:
        try:
            await self._call("GET", f"/repos/{repo}/branches/{branch}")
        except GitHubError as error:
            if error.status == 404:
                return False
            raise

        return True

    async def open_draft_pr(
        self,
        repo: str,
        *,
        base_branch: str,
        base_sha: str,
        branch: str,
        title: str,
        body: str,
        message: str,
        changes: list[FileChange],
    ) -> PullRequest:
        """Commit `changes` on top of `base_sha` as `branch`, and open a PR into `base_branch`."""
        base = await self._call("GET", f"/repos/{repo}/git/commits/{base_sha}")
        tree: list[dict[str, Any]] = []

        for change in changes:
            entry: dict[str, Any] = {"path": change.path, "mode": change.mode, "type": "blob"}

            if change.content is None:
                entry["sha"] = None
            else:
                blob = await self._call(
                    "POST",
                    f"/repos/{repo}/git/blobs",
                    {"content": base64.b64encode(change.content).decode(), "encoding": "base64"},
                )
                entry["sha"] = blob["sha"]

            tree.append(entry)

        new_tree = await self._call(
            "POST", f"/repos/{repo}/git/trees", {"base_tree": base["tree"]["sha"], "tree": tree}
        )
        commit = await self._call(
            "POST",
            f"/repos/{repo}/git/commits",
            {"message": message, "tree": new_tree["sha"], "parents": [base_sha]},
        )
        await self._call(
            "POST", f"/repos/{repo}/git/refs", {"ref": f"refs/heads/{branch}", "sha": commit["sha"]}
        )

        pull = {"title": title, "head": branch, "base": base_branch, "body": body}

        try:
            created = await self._call("POST", f"/repos/{repo}/pulls", {**pull, "draft": True})
        except GitHubError as error:
            # Draft PRs need a paid plan on private repos; say so in the title instead.
            if error.status != 422 or "draft" not in str(error).lower():
                raise
            created = await self._call(
                "POST", f"/repos/{repo}/pulls", {**pull, "title": f"[Draft] {title}"}
            )

        return PullRequest(
            number=created["number"], url=created["html_url"], draft=bool(created.get("draft"))
        )
