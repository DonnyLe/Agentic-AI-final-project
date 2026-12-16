"""The meeting host's Google Calendar: sign-in, busy/free lookups and tentative holds.

One Google account is connected: the host's. Kangaroo reads only busy blocks (never event
titles) for attendees whose calendars are shared with the host, and creates holds on the
host's own calendar. No LLM ever sees the token: the evidence tool and the approval step
call this module from code.
"""

import base64
import json
import logging
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import httpx
from cryptography.fernet import Fernet, InvalidToken

from kangaroo.config import Settings
from kangaroo.db.records import GoogleConnection
from kangaroo.db.repository import Repository

logger = logging.getLogger(__name__)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
CALENDAR_API = "https://www.googleapis.com/calendar/v3"
# Refresh a little before Google's expiry, so a call never starts with a dead token.
EXPIRY_MARGIN_SECONDS = 60


class CalendarError(RuntimeError):
    """Google Calendar couldn't do what was asked; the message is safe to show."""


class NotConnectedError(CalendarError):
    def __init__(self) -> None:
        super().__init__(
            "Google Calendar isn't connected. The host can connect it in the meeting room."
        )


@dataclass(frozen=True)
class Busy:
    start: datetime
    end: datetime


@dataclass(frozen=True)
class CreatedEvent:
    event_id: str
    url: str


class CalendarClient(Protocol):
    async def connected_email(self) -> str | None:
        """The host's email, or None while no account is connected."""
        ...

    async def free_busy(
        self, emails: list[str], start: datetime, end: datetime
    ) -> dict[str, list[Busy] | None]:
        """Busy blocks per email in [start, end); None where the host can't see the calendar."""
        ...

    async def create_hold(
        self,
        title: str,
        description: str,
        start: datetime,
        end: datetime,
        attendee_emails: list[str],
    ) -> CreatedEvent: ...


class TokenCipher:
    """Encrypts the refresh token at rest with KANGAROO_SECRET_KEY."""

    def __init__(self, key: str) -> None:
        if not key:
            raise CalendarError("Set KANGAROO_SECRET_KEY before connecting Google Calendar.")

        try:
            self._fernet = Fernet(key.encode())
        except ValueError as error:
            raise CalendarError("KANGAROO_SECRET_KEY isn't a valid Fernet key.") from error

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, value: str) -> str:
        try:
            return self._fernet.decrypt(value.encode()).decode()
        except InvalidToken as error:
            raise CalendarError(
                "The stored Google token can't be read with this KANGAROO_SECRET_KEY. "
                "Connect Google Calendar again."
            ) from error


def id_token_email(id_token: str) -> str:
    """The email claim of an ID token received straight from Google's token endpoint over TLS,
    which Google's OpenID docs allow reading without verifying the signature."""
    try:
        payload = id_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError) as error:
        raise CalendarError("Google's sign-in reply had no readable ID token.") from error

    email = claims.get("email")

    if not isinstance(email, str) or not email:
        raise CalendarError("Google's sign-in reply didn't include an email.")

    return email


def _google_error(response: httpx.Response, doing: str) -> CalendarError:
    try:
        detail = response.json()
        message = detail.get("error_description") or detail.get("error", {}).get("message")
    except ValueError:
        message = None

    return CalendarError(
        f"Google refused to {doing} ({response.status_code}): {message or 'no detail'}"
    )


class GoogleCalendar:
    """The real client. Reads the host's connection from the repository on each use."""

    def __init__(
        self, settings: Settings, repo: Repository, http: httpx.AsyncClient | None = None
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.http = http or httpx.AsyncClient(timeout=20)
        self._access: tuple[str, float] | None = None

    @property
    def missing_settings(self) -> list[str]:
        """The settings still blank that connecting needs."""
        settings = self.settings
        required = {
            "GOOGLE_CLIENT_ID": settings.google_client_id,
            "GOOGLE_CLIENT_SECRET": settings.google_client_secret.get_secret_value(),
            "KANGAROO_SECRET_KEY": settings.kangaroo_secret_key.get_secret_value(),
        }

        return [name for name, value in required.items() if not value]

    @property
    def configured(self) -> bool:
        return not self.missing_settings

    # --- sign-in -------------------------------------------------------------------------

    def authorization_url(self, state: str) -> str:
        if not self.settings.google_client_id:
            raise CalendarError("Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET first.")

        query = {
            "client_id": self.settings.google_client_id,
            "redirect_uri": self.settings.google_redirect_uri,
            "response_type": "code",
            "scope": self.settings.google_scopes,
            # A refresh token, so the host signs in once rather than every hour.
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
        }

        return f"{AUTH_URL}?{urllib.parse.urlencode(query)}"

    async def finish_sign_in(self, code: str) -> str:
        """Trade the callback's code for tokens, store the host's connection; returns the email."""
        cipher = TokenCipher(self.settings.kangaroo_secret_key.get_secret_value())
        response = await self.http.post(
            TOKEN_URL,
            data={
                "code": code,
                "client_id": self.settings.google_client_id,
                "client_secret": self.settings.google_client_secret.get_secret_value(),
                "redirect_uri": self.settings.google_redirect_uri,
                "grant_type": "authorization_code",
            },
        )

        if response.status_code != 200:
            raise _google_error(response, "finish signing in")

        tokens = response.json()
        refresh = tokens.get("refresh_token")

        if not refresh:
            raise CalendarError(
                "Google sent no refresh token. Remove Kangaroo's access in your Google "
                "account settings and connect again."
            )

        email = id_token_email(tokens.get("id_token", ""))
        await self.repo.save_google_connection(
            GoogleConnection(
                email=email,
                refresh_token=cipher.encrypt(refresh),
                scopes=tokens.get("scope", self.settings.google_scopes),
                connected_at=datetime.now().astimezone(),
            )
        )
        self._access = (tokens["access_token"], time.monotonic() + tokens.get("expires_in", 0))
        logger.info("Google Calendar connected for %s", email)

        return email

    async def disconnect(self) -> None:
        """Forget the connection, and ask Google to revoke it (best effort)."""
        connection = await self.repo.get_google_connection()
        await self.repo.delete_google_connection()
        self._access = None

        if connection is None:
            return

        try:
            cipher = TokenCipher(self.settings.kangaroo_secret_key.get_secret_value())
            await self.http.post(
                REVOKE_URL, data={"token": cipher.decrypt(connection.refresh_token)}
            )
        except (CalendarError, httpx.HTTPError):
            logger.warning("couldn't revoke the Google token; it was deleted here anyway")

    # --- calendar ------------------------------------------------------------------------

    async def connected_email(self) -> str | None:
        connection = await self.repo.get_google_connection()

        return connection.email if connection else None

    async def _token(self) -> str:
        if self._access and time.monotonic() < self._access[1] - EXPIRY_MARGIN_SECONDS:
            return self._access[0]

        connection = await self.repo.get_google_connection()

        if connection is None:
            raise NotConnectedError

        cipher = TokenCipher(self.settings.kangaroo_secret_key.get_secret_value())
        response = await self.http.post(
            TOKEN_URL,
            data={
                "client_id": self.settings.google_client_id,
                "client_secret": self.settings.google_client_secret.get_secret_value(),
                "refresh_token": cipher.decrypt(connection.refresh_token),
                "grant_type": "refresh_token",
            },
        )

        if response.status_code != 200:
            raise _google_error(response, "refresh the calendar connection")

        tokens = response.json()
        self._access = (tokens["access_token"], time.monotonic() + tokens.get("expires_in", 0))

        return self._access[0]

    async def free_busy(
        self, emails: list[str], start: datetime, end: datetime
    ) -> dict[str, list[Busy] | None]:
        if not emails:
            return {}

        response = await self.http.post(
            f"{CALENDAR_API}/freeBusy",
            headers={"Authorization": f"Bearer {await self._token()}"},
            json={
                "timeMin": start.isoformat(),
                "timeMax": end.isoformat(),
                "items": [{"id": email} for email in emails],
            },
        )

        if response.status_code != 200:
            raise _google_error(response, "read availability")

        calendars = response.json().get("calendars", {})

        return {email: _busy_blocks(calendars.get(email)) for email in emails}

    async def create_hold(
        self,
        title: str,
        description: str,
        start: datetime,
        end: datetime,
        attendee_emails: list[str],
    ) -> CreatedEvent:
        response = await self.http.post(
            f"{CALENDAR_API}/calendars/primary/events",
            params={"sendUpdates": self.settings.google_send_updates},
            headers={"Authorization": f"Bearer {await self._token()}"},
            json={
                "summary": title,
                "description": description,
                "start": {"dateTime": start.isoformat()},
                "end": {"dateTime": end.isoformat()},
                "status": "tentative",
                "attendees": [{"email": email} for email in attendee_emails],
            },
        )

        if response.status_code not in (200, 201):
            raise _google_error(response, "create the hold")

        event = response.json()

        return CreatedEvent(event_id=event["id"], url=event.get("htmlLink", ""))


def _busy_blocks(calendar: object) -> list[Busy] | None:
    """A calendar's busy blocks, or None when Google reports an error (not shared, not found)."""
    if not isinstance(calendar, dict) or calendar.get("errors"):
        return None

    return [
        Busy(datetime.fromisoformat(block["start"]), datetime.fromisoformat(block["end"]))
        for block in calendar.get("busy", [])
    ]
