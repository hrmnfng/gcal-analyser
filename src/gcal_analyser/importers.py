"""Calendar event import adapters."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from icalendar import Calendar

from gcal_analyser.models import CalendarEvent


def _read_json_events(path: Path) -> list[CalendarEvent]:
    data: Any = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("events", data.get("items", []))
    if not isinstance(data, list):
        raise ValueError(
            "JSON input must be an event list or contain an 'events' array"
        )
    return [
        CalendarEvent.from_google(item)
        for item in data
        if isinstance(item, dict)
    ]


def _ics_attendees(component: Any) -> list[str]:
    """Return available display names and addresses from ICS attendees."""
    properties = component.get("attendee", [])
    if not isinstance(properties, list):
        properties = [properties]
    attendees = []
    for attendee in properties:
        address = str(attendee)
        if address.lower().startswith("mailto:"):
            address = address[7:]
        name = str(attendee.params.get("CN") or "").strip()
        if name and address and name.casefold() != address.casefold():
            attendees.append(f"{name} <{address}>")
        else:
            attendees.append(name or address)
    return attendees


def _read_ics_events(path: Path) -> list[CalendarEvent]:
    calendar = Calendar.from_ical(path.read_bytes())
    events: list[CalendarEvent] = []
    for component in calendar.walk("VEVENT"):
        start_prop = component.get("dtstart")
        if start_prop is None:
            continue
        start = start_prop.dt
        end_prop = component.get("dtend")
        if end_prop is not None:
            end = end_prop.dt
        elif component.get("duration") is not None:
            end = start + component.decoded("duration")
        else:
            end = start
        recurring_id = component.get("uid")
        # A UID identifies a series; standalone events are grouped by title.
        is_series = (
            component.get("rrule") is not None
            or component.get("recurrence-id") is not None
        )
        item = {
            "id": str(component.get("uid", f"ics-{len(events)}"))
            + ":"
            + str(component.get("recurrence-id", start)),
            "title": str(component.get("summary", "(untitled)")),
            "start": start,
            "end": end,
            "all_day": not hasattr(start, "hour"),
            "recurring_event_id": str(recurring_id)
            if is_series and recurring_id
            else None,
            "status": str(component.get("status", "confirmed")),
            "attendees": _ics_attendees(component),
        }
        events.append(CalendarEvent.from_dict(item))
    return events


def import_events(path: Path) -> list[CalendarEvent]:
    """Read a Google-shaped JSON file or an RFC 5545 ICS calendar."""
    if not path.is_file():
        raise FileNotFoundError(f"Input file does not exist: {path}")
    suffix = path.suffix.lower()
    if suffix == ".ics":
        return _read_ics_events(path)
    if suffix == ".json":
        return _read_json_events(path)
    raise ValueError(f"Unsupported input format {suffix!r}; use .ics or .json")
