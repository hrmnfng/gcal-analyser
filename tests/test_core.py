from __future__ import annotations

import json
from argparse import Namespace
from pathlib import Path

from gcal_analyser.analytics import build_summary
from gcal_analyser.categorize import assign_category, load_config, load_overrides
from gcal_analyser.cli import _google_time_bounds, main
from gcal_analyser.importers import import_events
from gcal_analyser.models import CalendarEvent
from gcal_analyser.render import render_html


CONFIG = {
    "shared_categories": ["relationships", "family", "health", "career", "self-care"],
    "category_rules": {"career": ["planning", "meeting"]},
    "timezone": "America/New_York",
    "friend": "default",
    "fragmented_day_event_threshold": 2,
}


def event(title: str, start: str, end: str, *, all_day: bool = False) -> CalendarEvent:
    return CalendarEvent.from_dict({"title": title, "start": start, "end": end, "all_day": all_day})


def test_duration_is_elapsed_before_timezone_display_conversion() -> None:
    item = CalendarEvent.from_dict(
        {
            "title": "DST crossing",
            "start": "2026-03-08T01:30:00-05:00",
            "end": "2026-03-08T03:30:00-04:00",
        }
    )
    assert item.duration_minutes == 60


def test_all_day_events_are_counted_separately() -> None:
    item = CalendarEvent.from_dict(
        {"title": "Holiday", "start": "2026-05-01", "end": "2026-05-02"}
    )
    summary = build_summary([item], CONFIG)
    assert summary["all_day_event_count"] == 1
    assert summary["timed_event_hours"] == 0
    uncategorized = next(
        category for category in summary["categories"] if category["name"] == "Uncategorized"
    )
    assert uncategorized["count"] == 1


def test_override_takes_precedence_over_rules(tmp_path: Path) -> None:
    path = tmp_path / "overrides.csv"
    path.write_text("title,category\nweekly planning,health\n", encoding="utf-8")
    overrides = load_overrides(path, set(CONFIG["shared_categories"]))
    category, source = assign_category(
        "Weekly Planning", CONFIG["category_rules"], overrides, set(CONFIG["shared_categories"])
    )
    assert (category, source) == ("health", "override")


def test_overlaps_are_flagged_without_deduplicating_event_hours() -> None:
    items = [
        event("Planning meeting", "2026-05-01T09:00:00Z", "2026-05-01T11:00:00Z"),
        event("Team meeting", "2026-05-01T10:00:00Z", "2026-05-01T12:00:00Z"),
    ]
    summary = build_summary(items, CONFIG)
    assert summary["overlap_pair_count"] == 1
    assert summary["timed_event_hours"] == 4
    assert summary["categorized_event_hours"] == 4
    career = next(category for category in summary["categories"] if category["name"] == "career")
    assert career["count"] == 2
    assert career["hours"] == 4


def test_date_range_includes_overlapping_events_and_clips_timed_hours() -> None:
    config = {**CONFIG, "timezone": "UTC", "date_from": "2025-01-01", "date_to": "2025-12-31"}
    items = [
        event("Planning meeting", "2024-12-31T23:30:00Z", "2025-01-01T00:30:00Z"),
        event("Team meeting", "2025-01-01T08:00:00Z", "2025-01-01T09:00:00Z"),
        event("Planning meeting", "2025-12-31T23:00:00Z", "2026-01-01T02:00:00Z"),
        event("Planning meeting", "2026-02-01T09:00:00Z", "2026-02-01T10:00:00Z"),
    ]
    summary = build_summary(items, config)
    assert summary["event_count"] == 3
    assert summary["timed_event_hours"] == 2.5
    assert summary["date_from"] == "2025-01-01"
    assert summary["date_to"] == "2025-12-31"


def test_config_defaults_to_sydney_and_google_year_bounds_use_that_timezone(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text('shared_categories = ["career"]\n', encoding="utf-8")
    config = load_config(config_path)
    assert config["timezone"] == "Australia/Sydney"
    config.update(date_from="2025-01-01", date_to="2025-12-31")
    args = Namespace(year=None, date_from=None, date_to=None, time_min=None, time_max=None)
    assert _google_time_bounds(args, config) == (
        "2025-01-01T00:00:00+11:00",
        "2026-01-01T00:00:00+11:00",
    )


def test_html_and_summary_do_not_expose_event_titles() -> None:
    private_title = "Secret oncology appointment"
    recurring = CalendarEvent.from_dict(
        {
            "title": private_title,
            "start": "2026-05-01T09:00:00Z",
            "end": "2026-05-01T10:00:00Z",
            "recurring_event_id": "private-series-id",
        }
    )
    summary = build_summary([recurring], CONFIG)
    serialized = json.dumps(summary)
    html = render_html(summary)
    assert private_title not in serialized
    assert private_title not in html
    assert "Event type 1" in html
    assert 'data-view="count" aria-pressed="true"' in html
    assert 'data-view="hours" aria-pressed="false"' in html
    assert 'data-count="1" data-hours="1.00"' in html


def test_ics_import_and_cli_end_to_end(tmp_path: Path) -> None:
    ics = tmp_path / "calendar.ics"
    ics.write_text(
        "BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\n"
        "UID:evt-1\nSUMMARY:Project meeting\n"
        "DTSTART:20260501T090000Z\nDTEND:20260501T100000Z\n"
        "END:VEVENT\nEND:VCALENDAR\n",
        encoding="utf-8",
    )
    imported = import_events(ics)
    assert len(imported) == 1
    assert imported[0].title == "Project meeting"
    assert imported[0].duration_minutes == 60

    config = tmp_path / "config.toml"
    config.write_text(
        'timezone = "UTC"\nfriend = "test"\nfragmented_day_event_threshold = 2\n'
        'shared_categories = ["career"]\n[category_rules]\ncareer = ["meeting"]\n',
        encoding="utf-8",
    )
    output = tmp_path / "out"
    assert main(
        [
            "analyse",
            "--input",
            str(ics),
            "--config",
            str(config),
            "--output-dir",
            str(output),
            "--year",
            "2026",
        ]
    ) == 0
    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert summary["event_count"] == 1
    assert summary["categorized_event_hours"] == 1
    assert summary["date_from"] == "2026-01-01"
    assert summary["date_to"] == "2026-12-31"
    assert "Project meeting" not in (output / "wrapped.html").read_text(encoding="utf-8")
    assert not (tmp_path / ".gcal-analyser").exists()


def test_google_shaped_json_import_preserves_recurring_series(tmp_path: Path) -> None:
    source = tmp_path / "events.json"
    source.write_text(
        json.dumps(
            {
                "items": [
                    {
                        "id": "instance-1",
                        "summary": "Weekly planning",
                        "start": {"dateTime": "2026-05-01T09:00:00-04:00"},
                        "end": {"dateTime": "2026-05-01T10:00:00-04:00"},
                        "recurringEventId": "series-1",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    imported = import_events(source)
    assert len(imported) == 1
    assert imported[0].recurring_event_id == "series-1"
    assert imported[0].duration_minutes == 60
