"""Calendar holds from a meeting: who the attendees are, whether they're free, and the checks
(policy R3.1 to R3.3) a hold must pass before it is created on a real calendar."""

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import JsonValue

from kangaroo.ai.agents.guards import same_person
from kangaroo.integrations.google_calendar import Busy, CalendarClient
from kangaroo.models.decision import ActionDraft

# R3.3: a hold lasts at most 60 minutes unless a longer one was asked for.
MAX_HOLD_MINUTES = 60
DEFAULT_HOURS = "09:00-17:00"


class HoldError(ValueError):
    """The hold can't be created as drafted; the message says what's missing."""


@dataclass(frozen=True)
class Attendee:
    name: str
    email: str


@dataclass(frozen=True)
class HoldPlan:
    title: str
    description: str
    start: datetime
    end: datetime
    attendees: list[Attendee]


def zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def parse_time(value: str, tz: ZoneInfo) -> datetime:
    """An ISO 8601 time; one without an offset is read in the meeting's time zone."""
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError as error:
        raise HoldError(f"{value!r} isn't a date and time (ISO 8601).") from error

    return parsed if parsed.tzinfo else parsed.replace(tzinfo=tz)


def roster_entries(evidence: dict[str, JsonValue]) -> dict[str, dict[str, Any]]:
    roster = evidence.get("roster")

    if not isinstance(roster, dict):
        return {}

    return {k: v for k, v in roster.items() if isinstance(v, dict) and v.get("name")}


def resolve(
    names: list[str], roster: dict[str, dict[str, Any]]
) -> tuple[list[tuple[str, dict[str, Any]]], list[str]]:
    """Roster entries (id, entry) for the names, and the names that matched no one."""
    found: list[tuple[str, dict[str, Any]]] = []
    unresolved: list[str] = []

    for name in names:
        match = next(
            (
                (key, entry)
                for key, entry in roster.items()
                if key == name or same_person(name, str(entry["name"]))
            ),
            None,
        )

        if match is None:
            unresolved.append(name)
        elif match[0] not in {key for key, _ in found}:
            found.append(match)

    return found, unresolved


def plan_hold(draft: ActionDraft, evidence: dict[str, JsonValue], timezone: str | None) -> HoldPlan:
    """Check a drafted hold against R3.1 and R3.3; raises HoldError with what's wrong."""
    if not draft.start or not draft.end:
        raise HoldError("The hold has no start and end time. Reject it and ask for a time.")

    tz = zone(timezone)
    start, end = parse_time(draft.start, tz), parse_time(draft.end, tz)

    if end <= start:
        raise HoldError("The hold ends before it starts.")

    if end - start > timedelta(minutes=MAX_HOLD_MINUTES):
        raise HoldError(f"Holds are at most {MAX_HOLD_MINUTES} minutes (policy R3.3).")

    if start <= datetime.now(UTC):
        raise HoldError("The hold's start time has already passed.")

    if not draft.attendees:
        raise HoldError("The hold names no attendees (policy R3.1).")

    found, unresolved = resolve(draft.attendees, roster_entries(evidence))

    if unresolved:
        raise HoldError(f"Not in the meeting roster: {', '.join(unresolved)} (policy R3.1).")

    missing = [str(entry["name"]) for _, entry in found if not entry.get("email")]

    if missing:
        raise HoldError(f"No email on the roster for {', '.join(missing)}. Add it, then approve.")

    attendees = [Attendee(str(entry["name"]), str(entry["email"])) for _, entry in found]

    return HoldPlan(draft.title, draft.body, start, end, attendees)


def overlaps(blocks: list[Busy], start: datetime, end: datetime) -> bool:
    return any(block.start < end and start < block.end for block in blocks)


def _hours(entry: dict[str, Any]) -> tuple[time, time] | None:
    try:
        first, last = str(entry.get("hours") or DEFAULT_HOURS).split("-")
        return time.fromisoformat(first.strip()), time.fromisoformat(last.strip())
    except ValueError:
        return None


def _clock(moment: datetime, tz: ZoneInfo) -> str:
    return moment.astimezone(tz).strftime("%H:%M")


async def availability(
    calendar: CalendarClient,
    evidence: dict[str, JsonValue],
    timezone: str | None,
    attendees: list[str],
    start_text: str,
    end_text: str,
) -> dict[str, JsonValue]:
    """Live availability in the shape of the corpus' `calendar_availability` evidence: busy
    blocks only (no titles), and "unknown" wherever the host can't see the calendar."""
    tz = zone(timezone)

    try:
        start, end = parse_time(start_text, tz), parse_time(end_text, tz)
    except HoldError as error:
        return {"error": str(error)}

    if end <= start:
        return {"error": "The proposed slot ends before it starts."}

    found, unresolved = resolve(attendees, roster_entries(evidence))
    emails = [str(entry["email"]) for _, entry in found if entry.get("email")]
    # The whole local day of the slot, so the reviewer sees the attendee's day around it.
    day_start = datetime.combine(start.astimezone(tz).date(), time.min, tz)
    busy = await calendar.free_busy(emails, day_start, day_start + timedelta(days=1))
    people: dict[str, JsonValue] = {}

    for key, entry in found:
        email = str(entry.get("email") or "")
        own_tz = zone(str(entry.get("tz") or timezone or "UTC"))
        blocks = busy.get(email) if email else None
        hours = _hours(entry)
        local_start, local_end = start.astimezone(own_tz), end.astimezone(own_tz)
        in_hours = (
            hours is not None
            and local_start.date() == local_end.date()
            and hours[0] <= local_start.time()
            and local_end.time() <= hours[1]
        )

        if not email:
            free: JsonValue = "unknown: no email on the roster"
        elif blocks is None:
            free = "unknown: calendar not shared with the host"
        else:
            free = not overlaps(blocks, start, end)

        people[key] = {
            "name": str(entry["name"]),
            "date": local_start.date().isoformat(),
            "tz": own_tz.key,
            "working_hours": str(entry.get("hours") or DEFAULT_HOURS),
            "busy": (
                "unknown"
                if blocks is None
                else [f"{_clock(b.start, own_tz)}-{_clock(b.end, own_tz)} busy" for b in blocks]
            ),
            "proposed_slot_local": f"{local_start:%H:%M}-{local_end:%H:%M} {local_start:%Z}",
            "within_working_hours": in_hours,
            "free_at_proposed_slot": free,
        }

    return {
        "source": "live Google Calendar (busy blocks only)",
        "requested_slot": {"start": start.isoformat(), "end": end.isoformat()},
        "duration_minutes": int((end - start).total_seconds() // 60),
        "calendar_availability": people,
        "unresolved_attendees": unresolved,
    }
