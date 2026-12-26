"""Privacy-aware calendar analytics and summary JSON contract."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from gcal_analyser.categorize import (
    CategoryOverrides,
    assign_category,
    display_category,
    normalize_title,
)
from gcal_analyser.models import CalendarEvent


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
    """Aggregate filtered events into a privacy-safe summary contract."""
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
    excluded_keys = set(excluded_keys) | {
        event.override_key
        for event in candidate_events
        if assigned_categories[event.id] is None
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
    title_counts: Counter[tuple[str, str | None, bool]] = Counter()
    all_day_count = 0
    uncategorized_count = 0
    timed_count = 0
    day_counts: Counter[str] = Counter()
    for event in active_events:
        category = assigned_categories[event.id]
        category_event_counts[category or "Uncategorized"] += 1
        title_counts[
            (
                normalize_title(event.title),
                event.recurring_event_id,
                event.all_day,
            )
        ] += 1
        if event.all_day:
            all_day_count += 1
            if category is None:
                uncategorized_count += 1
        else:
            timed_count += 1
            duration = event.duration_minutes or 0
            if category is None:
                uncategorized_count += 1
                category_minutes["Uncategorized"] += duration
            else:
                category_minutes[category] += duration
            day_counts[
                event.start.astimezone(target_zone).date().isoformat()
            ] += 1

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

    # Receipts are independent of taxonomy; raw titles stay local.
    top_types = sorted(
        (item for item in title_counts.items() if item[0][1] is not None),
        key=lambda item: (-item[1], item[0][0]),
    )[:5]
    recurring_receipts = [
        {"label": f"Event type {index}", "count": count}
        for index, (_identity, count) in enumerate(top_types, start=1)
    ]
    threshold = int(config.get("fragmented_day_event_threshold", 8))
    fragmented_days = sorted(
        day for day, count in day_counts.items() if count >= threshold
    )

    return {
        "schema_version": 1,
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
        "uncategorized_event_minutes": int(
            round(category_minutes["Uncategorized"])
        ),
        "uncategorized_event_hours": round(
            category_minutes["Uncategorized"] / 60, 2
        ),
        "categories": category_rows,
        "overlap_pair_count": _count_overlaps(active_events),
        "fragmented_day_count": len(fragmented_days),
        "top_recurring": recurring_receipts,
        "notes": [
            (
                "Timed event durations count independently; "
                "overlaps are flagged, not removed."
            ),
            "All-day events are counted separately from timed durations.",
            (
                "Reports omit titles, descriptions, locations, attendee data, "
                "and exact timestamps."
            ),
        ],
    }
