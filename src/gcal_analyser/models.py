"""Canonical event models and timestamp parsing."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timezone
from typing import Any


def parse_datetime(value: Any) -> tuple[datetime, bool]:
    """Parse calendar timestamps into UTC and identify all-day values."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime.combine(value, time.min, tzinfo=timezone.utc)
        return parsed, True
    elif isinstance(value, str):
        raw = value.strip()
        if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
            parsed = datetime.combine(
                date.fromisoformat(raw), time.min, tzinfo=timezone.utc
            )
            return parsed, True
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        parsed = datetime.fromisoformat(raw)
    else:
        raise ValueError(f"Unsupported date/time value: {value!r}")

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc), False


def _google_attendee_name(attendee: dict[str, Any]) -> str:
    """Return the available display name and email for a Google attendee."""
    name = str(attendee.get("displayName") or "").strip()
    email = str(attendee.get("email") or "").strip()
    if name and email and name.casefold() != email.casefold():
        return f"{name} <{email}>"
    return name or email


@dataclass(frozen=True, slots=True)
class CalendarEvent:
    """A normalized calendar event with UTC timestamps and source metadata."""

    # Calendar event metadata is a cohesive source record, including guests.
    # pylint: disable=too-many-instance-attributes

    id: str
    title: str
    start: datetime
    end: datetime
    all_day: bool = False
    recurring_event_id: str | None = None
    status: str = "confirmed"
    attendees: tuple[str, ...] = ()

    @property
    def duration_minutes(self) -> float | None:
        """Elapsed duration for timed events, or None for all-day events."""
        if self.all_day:
            return None
        seconds = (self.end - self.start).total_seconds()
        return max(0.0, seconds / 60)

    @property
    def override_key(self) -> str:
        """Return a stable series or event identity for manual decisions."""
        if self.recurring_event_id:
            return f"series:{self.recurring_event_id}"
        return f"event:{self.id}"

    def to_dict(self) -> dict[str, Any]:
        """Serialize the normalized event into JSON-compatible values."""
        data = asdict(self)
        data["start"] = self.start.isoformat()
        data["end"] = self.end.isoformat()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CalendarEvent:
        """Create an event from normalized or Google-shaped event data."""
        start, start_all_day = parse_datetime(data["start"])
        end, end_all_day = parse_datetime(data["end"])
        fallback_id = (
            f"{start.isoformat()}:{data.get('summary', data.get('title', ''))}"
        )
        return cls(
            id=str(data.get("id") or fallback_id),
            title=str(
                data.get("title", data.get("summary", "(untitled)"))
            ).strip()
            or "(untitled)",
            start=start,
            end=end,
            all_day=bool(data.get("all_day", start_all_day or end_all_day)),
            recurring_event_id=(
                str(
                    data.get("recurring_event_id")
                    or data.get("recurringEventId")
                )
                if data.get("recurring_event_id")
                or data.get("recurringEventId")
                else None
            ),
            status=str(data.get("status", "confirmed")).lower(),
            attendees=tuple(str(item) for item in data.get("attendees", ())),
        )

    @classmethod
    def from_google(cls, item: dict[str, Any]) -> CalendarEvent:
        """Create an event from a Google Calendar API event resource."""
        start_value = item.get("start", {})
        end_value = item.get("end", {})
        start, start_all_day = parse_datetime(
            start_value.get("dateTime", start_value.get("date"))
        )
        end, end_all_day = parse_datetime(
            end_value.get("dateTime", end_value.get("date"))
        )
        return cls(
            id=str(
                item.get("id", f"{start.isoformat()}:{item.get('summary', '')}")
            ),
            title=str(item.get("summary", "(untitled)")).strip()
            or "(untitled)",
            start=start,
            end=end,
            all_day=start_all_day or end_all_day,
            recurring_event_id=item.get("recurringEventId"),
            status=str(item.get("status", "confirmed")).lower(),
            attendees=tuple(
                _google_attendee_name(attendee)
                for attendee in item.get("attendees", [])
                if isinstance(attendee, dict)
                and (attendee.get("displayName") or attendee.get("email"))
            ),
        )
