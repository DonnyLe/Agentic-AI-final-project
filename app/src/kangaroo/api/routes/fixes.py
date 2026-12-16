"""Ticket fix routes: the shared repository setting, and each ticket's fixer status.

Architecture
------------
    [frontend profile panel]  GET/PUT/DELETE /api/settings/repo
        PUT --> parse_repo() / check_branch() [fixes/repo_settings.py]
            --> GitHubApp.repo_client(OPEN_PRS) [fixes/github.py]   (when the app is set up:
                proves it's installed there and may push; then repo_info / branch_exists)
            --> save_repo_settings() --> repo.put_setting("repo")
                              GET /api/settings/repo/choices   GitHubApp.installed_repos()
    [frontend ticket pill]    GET  /api/tickets/{action_id}/fix   latest job, or null
                              POST /api/tickets/{action_id}/fix   run it (again), no clarity check
        --> repo.get_action() (FILE_TICKET only) --> FixService.start(force=True)
"""

from fastapi import APIRouter, HTTPException, status

from kangaroo.api.schemas import RepoSettingsUpdate, RepoSettingsView
from kangaroo.api.services import Services, ServicesDep
from kangaroo.api.user import UserIdDep
from kangaroo.config import get_settings
from kangaroo.db.records import ActionRecord, FixJobRecord
from kangaroo.fixes.github import OPEN_PRS, GitHubError
from kangaroo.fixes.repo_settings import (
    RepoSettings,
    RepoSettingsError,
    check_branch,
    load_repo_settings,
    parse_repo,
    save_repo_settings,
)
from kangaroo.fixes.service import FixInProgressError
from kangaroo.models.decision import Operation

router = APIRouter(tags=["fixes"])


def _missing(svc: Services) -> list[str]:
    return svc.fixes.missing if svc.fixes else get_settings().fixes_missing


async def _view(svc: Services) -> RepoSettingsView:
    saved = await load_repo_settings(svc.repo)

    return RepoSettingsView(
        repo=saved.repo if saved else None,
        base_branch=saved.base_branch if saved else None,
        updated_by=saved.updated_by if saved else "",
        missing=_missing(svc),
        install_url=svc.fixes.github.install_url if svc.fixes and svc.fixes.github else None,
    )


@router.get("/settings/repo")
async def get_repo_settings(svc: ServicesDep) -> RepoSettingsView:
    return await _view(svc)


@router.put("/settings/repo")
async def put_repo_settings(
    body: RepoSettingsUpdate, svc: ServicesDep, user_id: UserIdDep
) -> RepoSettingsView:
    """Point ticket fixes at a repository. With the GitHub App set up, GitHub checks the app
    is installed there and may push branches and open PRs."""
    try:
        name = parse_repo(body.repo)
        branch = check_branch(body.base_branch) if body.base_branch else ""
    except RepoSettingsError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error

    app = svc.fixes.github if svc.fixes else None

    if app:
        try:
            github = await app.repo_client(name, OPEN_PRS)
            info = await github.repo_info(name)
            name, branch = info.full_name, branch or info.default_branch

            if not await github.branch_exists(name, branch):
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT, f"{name} has no branch {branch}."
                )
        except GitHubError as error:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error

    settings = RepoSettings(repo=name, base_branch=branch or "main", updated_by=user_id)
    await save_repo_settings(svc.repo, settings)

    return await _view(svc)


@router.get("/settings/repo/choices")
async def repo_choices(svc: ServicesDep) -> list[str]:
    """The repositories Kangaroo's GitHub App is installed on (empty without the app)."""
    app = svc.fixes.github if svc.fixes else None

    if app is None:
        return []

    try:
        return await app.installed_repos()
    except GitHubError as error:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(error)) from error


@router.delete("/settings/repo")
async def delete_repo_settings(svc: ServicesDep) -> RepoSettingsView:
    await save_repo_settings(svc.repo, None)

    return await _view(svc)


async def _ticket(svc: Services, action_id: int) -> ActionRecord:
    record = await svc.repo.get_action(action_id)

    if record is None or record.operation != Operation.FILE_TICKET.value:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No ticket TCK-{action_id}.")

    return record


@router.get("/tickets/{action_id}/fix")
async def get_ticket_fix(action_id: int, svc: ServicesDep) -> FixJobRecord | None:
    await _ticket(svc, action_id)

    return await svc.repo.latest_fix_job(action_id)


@router.post("/tickets/{action_id}/fix", status_code=status.HTTP_202_ACCEPTED)
async def start_ticket_fix(action_id: int, svc: ServicesDep) -> FixJobRecord:
    """Run the fixer on a ticket now, even one the clarity check held back."""
    ticket = await _ticket(svc, action_id)

    if svc.fixes is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Ticket fixes are off.")

    try:
        return await svc.fixes.start(ticket, force=True)
    except FixInProgressError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
