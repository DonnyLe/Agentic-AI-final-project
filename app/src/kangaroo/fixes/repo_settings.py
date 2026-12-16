"""The repository ticket fixes open PRs against: one setting shared by every user.

Architecture
------------
    [api/routes/fixes.py] GET/PUT /api/settings/repo
    [fixes/service.py]    FixService reads it when a job starts
            |
            v
    load_repo_settings() / save_repo_settings() --> repo.get_setting / put_setting("repo")
    parse_repo("https://github.com/acme/shop.git") --> "acme/shop"
"""

import re

from pydantic import BaseModel

from kangaroo.db.repository import Repository

SETTING_KEY = "repo"

_NAME = r"[A-Za-z0-9_.-]+"
_REPO = re.compile(rf"^(?P<owner>{_NAME})/(?P<name>{_NAME})$")
_URL = re.compile(
    rf"^(?:https?://)?(?:www\.)?github\.com[/:](?P<owner>{_NAME})/(?P<name>{_NAME}?)(?:\.git)?/?$"
)
_SSH = re.compile(rf"^git@github\.com:(?P<owner>{_NAME})/(?P<name>{_NAME}?)(?:\.git)?$")
_BRANCH = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")


class RepoSettingsError(ValueError):
    """The repository can't be used as given."""


class RepoSettings(BaseModel):
    # owner/name on github.com.
    repo: str
    # The branch PRs target; the repo's default branch when it was saved.
    base_branch: str
    updated_by: str = ""


def parse_repo(text: str) -> str:
    """`owner/name` from `owner/name`, a github.com URL, or an SSH clone address."""
    cleaned = text.strip()

    for pattern in (_REPO, _URL, _SSH):
        if match := pattern.match(cleaned):
            owner, name = match["owner"], match["name"].removesuffix(".git")

            if owner not in {".", ".."} and name not in {"", ".", ".."}:
                return f"{owner}/{name}"

    raise RepoSettingsError(
        f"{text.strip() or 'That'} isn't a GitHub repository. Use owner/name or its github.com URL."
    )


def check_branch(branch: str) -> str:
    cleaned = branch.strip()

    if not _BRANCH.match(cleaned) or ".." in cleaned or cleaned.startswith(("/", "-")):
        raise RepoSettingsError(f"{cleaned or 'That'} isn't a branch name.")

    return cleaned


async def load_repo_settings(repo: Repository) -> RepoSettings | None:
    value = await repo.get_setting(SETTING_KEY)

    return RepoSettings.model_validate(value) if value else None


async def save_repo_settings(repo: Repository, settings: RepoSettings | None) -> None:
    value = settings.model_dump() if settings else None
    await repo.put_setting(SETTING_KEY, value, settings.updated_by if settings else "")
