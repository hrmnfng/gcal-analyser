"""Calendar analytics and the local summary JSON contract."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
import re
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from gcal_analyser.categorize import (
    CategoryOverrides,
    assign_category,
    display_category,
)
from gcal_analyser.models import CalendarEvent

_EMAIL_PATTERN = re.compile(
    r"[A-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Z0-9-]+(?:\.[A-Z0-9-]+)+",
    flags=re.IGNORECASE,
)
_WEEKDAY_NAMES = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
_WINDOW_NAMES = {
    "morning": "Morning (06:00–11:59)",
    "afternoon": "Afternoon (12:00–17:59)",
    "evening": "Evening (18:00–21:59)",
    "night": "Night (22:00–05:59)",
}


def _attendee_emails(attendees: tuple[str, ...]) -> set[str]:
    """Extract normalized email identities from attendee labels."""
    return {
        match.group(0).casefold()
        for attendee in attendees
        for match in _EMAIL_PATTERN.finditer(attendee)
    }


def _activity_window(hour: int) -> str:
    """Return the display label for a local start-hour window."""
    if 6 <= hour < 12:
        return _WINDOW_NAMES["morning"]
    if 12 <= hour < 18:
        return _WINDOW_NAMES["afternoon"]
    if 18 <= hour < 22:
        return _WINDOW_NAMES["evening"]
    return _WINDOW_NAMES["night"]


def _most_common(counter: Counter[Any]) -> tuple[Any, int] | None:
    """Return one deterministic most-common item from a counter."""
    if not counter:
        return None
    return min(counter.items(), key=lambda item: (-item[1], str(item[0])))


def _count_overlaps(events: list[CalendarEvent]) -> int:
    timed = sorted(
        (
            event
            for event in events
            if not event.all_day and (event.duration_minutes or 0) > 0
        ),
        key=lambda event: event.start,
    )
    active: list[CalendarEvent] = []
    overlaps = 0
    for event in timed:
        active = [other for other in active if other.end > event.start]
        overlaps += len(active)
        active.append(event)
    return overlaps


def _filter_to_date_range(
    events: list[CalendarEvent],
    target_zone: ZoneInfo,
    date_from: date | None,
    date_to: date | None,
) -> list[CalendarEvent]:
    """Keep events in the inclusive date range and clip timed durations."""
    if date_from is None and date_to is None:
        return events
    lower = (
        datetime.combine(date_from, time.min, tzinfo=target_zone).astimezone(
            timezone.utc
        )
        if date_from is not None
        else None
    )
    upper = None
    if date_to is not None:
        try:
            upper_date = date_to + timedelta(days=1)
        except OverflowError as exc:
            raise ValueError("date-to must be before 9999-12-31") from exc
        upper = datetime.combine(
            upper_date, time.min, tzinfo=target_zone
        ).astimezone(timezone.utc)

    filtered: list[CalendarEvent] = []
    for event in events:
        if event.all_day:
            # Import adapters represent all-day dates at UTC midnight.
            if date_from is not None and event.end.date() <= date_from:
                continue
            if date_to is not None and event.start.date() > date_to:
                continue
            filtered.append(event)
            continue
        if lower is not None and event.end <= lower:
            continue
        if upper is not None and event.start >= upper:
            continue
        clipped_start = (
            max(event.start, lower) if lower is not None else event.start
        )
        clipped_end = min(event.end, upper) if upper is not None else event.end
        filtered.append(replace(event, start=clipped_start, end=clipped_end))
    return filtered


def build_summary(
    events: list[CalendarEvent],
    config: dict[str, Any],
    overrides: CategoryOverrides | dict[str, str] | None = None,
) -> dict[str, Any]:
    """Aggregate filtered events into the local summary contract."""
    # Keep correlated totals in one pass so they share inclusion rules.
    # pylint: disable=too-many-locals,too-many-statements
    categories = set(config["shared_categories"]) | {"misc"}
    rules = config.get("category_rules", {})
    if isinstance(overrides, CategoryOverrides):
        category_overrides = overrides.categories
        excluded_keys = overrides.excluded_keys
    else:
        category_overrides = overrides or {}
        excluded_keys = frozenset()
    try:
        target_zone = ZoneInfo(config.get("timezone", "Australia/Sydney"))
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Unknown timezone: {config.get('timezone')}") from exc

    date_from = (
        date.fromisoformat(config["date_from"])
        if config.get("date_from")
        else None
    )
    date_to = (
        date.fromisoformat(config["date_to"]) if config.get("date_to") else None
    )
    if date_from is not None and date_to is not None and date_from > date_to:
        raise ValueError("date-from must be on or before date-to")

    ranged_events = _filter_to_date_range(
        events, target_zone, date_from, date_to
    )
    candidate_events = [
        event
        for event in ranged_events
        if event.status != "cancelled" and event.end >= event.start
    ]
    assigned_categories = {
        event.id: assign_category(event, rules, category_overrides, categories)[
            0
        ]
        for event in candidate_events
    }
    uncategorized_events = [
        event
        for event in candidate_events
        if assigned_categories[event.id] is None
    ]
    uncategorized_count = len(uncategorized_events)
    uncategorized_minutes = sum(
        event.duration_minutes or 0
        for event in uncategorized_events
        if not event.all_day
    )
    excluded_keys = set(excluded_keys) | {
        event.override_key for event in uncategorized_events
    }
    excluded_event_count = sum(
        event.override_key in excluded_keys for event in candidate_events
    )
    active_events = [
        event
        for event in candidate_events
        if event.override_key not in excluded_keys
    ]
    category_minutes: Counter[str] = Counter()
    category_event_counts: Counter[str] = Counter()
    category_events: dict[str, list[dict[str, Any]]] = defaultdict(list)
    all_day_count = 0
    timed_count = 0
    day_counts: Counter[str] = Counter()
    weekday_counts: Counter[str] = Counter()
    start_hour_counts: Counter[int] = Counter()
    window_counts: Counter[str] = Counter()
    attendee_frequency: Counter[str] = Counter()
    attendee_minutes: Counter[str] = Counter()
    for event in sorted(active_events, key=lambda item: item.start):
        category = assigned_categories[event.id]
        category_event_counts[category or "Uncategorized"] += 1
        local_start = (
            event.start
            if event.all_day
            else event.start.astimezone(target_zone)
        )
        when = (
            local_start.strftime("%a %d %b %Y")
            if event.all_day
            else local_start.strftime("%a %d %b %Y, %H:%M")
        )
        category_events[category or "Uncategorized"].append(
            {
                "title": event.title,
                "when": when,
                "attendees": list(event.attendees),
                "duration_minutes": (
                    int(round(event.duration_minutes or 0))
                    if not event.all_day
                    else None
                ),
                "all_day": event.all_day,
                "recurring": event.recurring_event_id is not None,
            }
        )
        emails = _attendee_emails(event.attendees)
        self_email = str(config.get("self_email", "")).casefold()
        if self_email:
            emails.discard(self_email)
        attendee_frequency.update(emails)
        if event.all_day:
            all_day_count += 1
        else:
            timed_count += 1
            duration = event.duration_minutes or 0
            category_minutes[category] += duration
            local_timed_start = event.start.astimezone(target_zone)
            day_counts[local_timed_start.date().isoformat()] += 1
            weekday_counts[_WEEKDAY_NAMES[local_timed_start.weekday()]] += 1
            start_hour_counts[local_timed_start.hour] += 1
            window_counts[_activity_window(local_timed_start.hour)] += 1
            for email in emails:
                attendee_minutes[email] += duration

    total_timed_minutes = sum(
        event.duration_minutes or 0
        for event in active_events
        if not event.all_day
    )
    categorized_minutes = sum(
        minutes
        for category, minutes in category_minutes.items()
        if category != "Uncategorized"
    )
    total_for_share = sum(category_minutes.values())
    all_categories = set(category_event_counts) | set(category_minutes)
    all_categories.update(config["shared_categories"])
    category_rows = [
        {
            "name": display_category(category),
            "count": category_event_counts[category],
            "minutes": int(round(category_minutes[category])),
            "hours": round(category_minutes[category] / 60, 2),
            "share_percent": (
                round(category_minutes[category] / total_for_share * 100, 1)
                if total_for_share
                else 0
            ),
            "events": category_events[category],
        }
        for category in sorted(
            all_categories,
            key=lambda name: (
                -category_event_counts[name],
                -category_minutes[name],
                name,
            ),
        )
    ]

    threshold = int(config.get("fragmented_day_event_threshold", 8))
    fragmented_days = sorted(
        day for day, count in day_counts.items() if count >= threshold
    )
    most_common_weekday = _most_common(weekday_counts)
    most_common_hour = _most_common(start_hour_counts)
    most_common_window = _most_common(window_counts)
    most_frequent_attendee = _most_common(attendee_frequency)
    most_time_attendee = _most_common(attendee_minutes)

    return {
        "schema_version": 2,
        "friend": str(config.get("friend", "default")),
        "timezone": str(config.get("timezone", "Australia/Sydney")),
        "date_from": date_from.isoformat() if date_from else None,
        "date_to": date_to.isoformat() if date_to else None,
        "event_count": len(active_events),
        "excluded_event_count": excluded_event_count,
        "timed_event_count": timed_count,
        "all_day_event_count": all_day_count,
        "timed_event_hours": round(total_timed_minutes / 60, 2),
        "timed_event_minutes": int(round(total_timed_minutes)),
        "categorized_event_hours": round(categorized_minutes / 60, 2),
        "uncategorized_event_count": uncategorized_count,
        "uncategorized_event_minutes": int(round(uncategorized_minutes)),
        "uncategorized_event_hours": round(uncategorized_minutes / 60, 2),
        "categories": category_rows,
        "activity_patterns": {
            "most_common_weekday": (
                {
                    "label": most_common_weekday[0],
                    "event_count": most_common_weekday[1],
                }
                if most_common_weekday
                else None
            ),
            "most_common_hour": (
                {
                    "label": f"{most_common_hour[0]:02d}:00",
                    "event_count": most_common_hour[1],
                }
                if most_common_hour
                else None
            ),
            "most_common_window": (
                {
                    "label": most_common_window[0],
                    "event_count": most_common_window[1],
                }
                if most_common_window
                else None
            ),
        },
        "attendee_patterns": {
            "most_frequent": (
                {
                    "email": most_frequent_attendee[0],
                    "event_count": most_frequent_attendee[1],
                }
                if most_frequent_attendee
                else None
            ),
            "most_time": (
                {
                    "email": most_time_attendee[0],
                    "minutes": int(round(most_time_attendee[1])),
                }
                if most_time_attendee
                else None
            ),
        },
        "overlap_pair_count": _count_overlaps(active_events),
        "fragmented_day_count": len(fragmented_days),
        "notes": [
            (
                "Timed event durations count independently; "
                "overlaps are flagged, not removed."
            ),
            "All-day events are counted separately from timed durations.",
            (
                "Activity patterns use local timed-event start times. "
                "Attendee rankings use email addresses only."
            ),
            "This local report includes event titles, times, and guests.",
        ],
    }
