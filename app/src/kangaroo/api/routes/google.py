"""Connecting the meeting host's Google Calendar (KANGAROO_CALENDAR=google)."""

import secrets
import time
import urllib.parse
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from kangaroo.api.services import ServicesDep
from kangaroo.integrations.google_calendar import CalendarError, GoogleCalendar

router = APIRouter(tags=["google"])
# Google redirects the browser here, so it can't carry the access token; `state` guards it.
callback_router = APIRouter(tags=["google"])

STATE_TTL_SECONDS = 600


class GoogleStatus(BaseModel):
    # False when KANGAROO_CALENDAR is "simulated": holds stay inside Kangaroo.
    enabled: bool
    # False until GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET and KANGAROO_SECRET_KEY are set.
    configured: bool = False
    # Which of those are still blank, for the setup hint.
    missing: list[str] = []
    connected: bool
    email: str | None


def _calendar(svc: ServicesDep) -> GoogleCalendar:
    if svc.calendar is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Google Calendar is off (KANGAROO_CALENDAR=simulated)."
        )

    return svc.calendar


def _states(request: Request) -> dict[str, float]:
    states: dict[str, float] = request.app.state.google_states
    now = time.monotonic()

    for expired in [s for s, until in states.items() if until < now]:
        del states[expired]

    return states


@router.get("/google/status")
async def google_status(svc: ServicesDep) -> GoogleStatus:
    if svc.calendar is None:
        return GoogleStatus(enabled=False, connected=False, email=None)

    email = await svc.calendar.connected_email()

    return GoogleStatus(
        enabled=True,
        configured=svc.calendar.configured,
        missing=svc.calendar.missing_settings,
        connected=email is not None,
        email=email,
    )


@router.get("/google/connect")
async def google_connect(request: Request, svc: ServicesDep) -> RedirectResponse:
    """Send the host to Google's consent screen."""
    calendar = _calendar(svc)
    state = secrets.token_urlsafe(24)
    _states(request)[state] = time.monotonic() + STATE_TTL_SECONDS

    try:
        return RedirectResponse(calendar.authorization_url(state))
    except CalendarError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error


@router.post("/google/disconnect")
async def google_disconnect(svc: ServicesDep) -> GoogleStatus:
    await _calendar(svc).disconnect()

    return GoogleStatus(enabled=True, configured=True, connected=False, email=None)


def _back_to_room(**query: str) -> RedirectResponse:
    """Back to the meeting room, with the outcome in the query (the hash holds the route)."""
    return RedirectResponse(f"/?{urllib.parse.urlencode(query)}#/meeting")


@callback_router.get("/google/callback", include_in_schema=False)
async def google_callback(
    request: Request,
    svc: ServicesDep,
    state: Annotated[str, Query(max_length=128)] = "",
    code: Annotated[str, Query(max_length=2048)] = "",
    error: Annotated[str, Query(max_length=256)] = "",
) -> RedirectResponse:
    if _states(request).pop(state, None) is None:
        return _back_to_room(google="error", message="The sign-in link expired. Try again.")

    if error or not code:
        return _back_to_room(google="error", message=f"Google sign-in was cancelled ({error}).")

    try:
        email = await _calendar(svc).finish_sign_in(code)
    except (CalendarError, HTTPException) as failure:
        detail = failure.detail if isinstance(failure, HTTPException) else str(failure)
        return _back_to_room(google="error", message=str(detail))

    return _back_to_room(google="connected", email=email)
