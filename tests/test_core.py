"""Behavior tests for calendar import, analysis, rendering, and triage."""

from __future__ import annotations

# Descriptive pytest test names serve as the scenario documentation.
# pylint: disable=missing-function-docstring

import csv
import json
import sys
from argparse import Namespace
from pathlib import Path
from urllib.request import Request, urlopen

import pytest

from gcal_analyser.analytics import build_summary
from gcal_analyser.categorize import (
    assign_category,
    load_config,
    load_overrides,
)
from gcal_analyser.cli import (
    _available_analysis_years,
    _default_overrides_path,
    _google_time_bounds,
    _needs_portable_year_prompt,
    _portable_arguments,
    main,
)
from gcal_analyser.importers import import_events
from gcal_analyser.models import CalendarEvent
from gcal_analyser.render import format_duration, render_html
from gcal_analyser.resources import package_text
from gcal_analyser.triage import render_triage_html


CONFIG = {
    "shared_categories": [
        "relationships",
        "friends",
        "family",
        "health",
        "career",
        "self-care",
    ],
    "category_rules": {"career": ["planning", "meeting"]},
    "timezone": "America/New_York",
    "friend": "default",
    "fragmented_day_event_threshold": 2,
}


def event(
    title: str, start: str, end: str, *, all_day: bool = False
) -> CalendarEvent:
    return CalendarEvent.from_dict(
        {"title": title, "start": start, "end": end, "all_day": all_day}
    )


def test_triage_javascript_is_available_as_package_data() -> None:
    assert "fetch('/complete'" in package_text("triage.js")


def test_default_overrides_name_prefers_legacy_fallback(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    legacy = tmp_path / "categories.csv"
    legacy.write_text("event_key,title,category,exclude\n", encoding="utf-8")

    assert _default_overrides_path() == Path("categories.csv")

    (tmp_path / "triaged-categories.csv").write_text(
        "event_key,title,category,exclude\n", encoding="utf-8"
    )
    assert _default_overrides_path() == Path("triaged-categories.csv")


def test_portable_app_maps_dropped_calendar_file(monkeypatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "argv", ["gcal-analyser", "calendar.ics"])

    assert _portable_arguments(None) == [
        "analyse",
        "--input",
        "calendar.ics",
    ]


def test_portable_app_uses_selected_calendar(monkeypatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "argv", ["gcal-analyser"])

    assert _portable_arguments(None, Path("calendar.ics")) == [
        "analyse",
        "--input",
        "calendar.ics",
    ]


def test_portable_app_respects_configured_date_range(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text(
        'date_from = "2026-04-01"\ndate_to = "2026-09-30"\n'
        'timezone = "UTC"\nshared_categories = ["career"]\n',
        encoding="utf-8",
    )
    args = Namespace(
        command="analyse",
        input=Path("calendar.ics"),
        year=None,
        date_from=None,
        date_to=None,
        time_min=None,
        time_max=None,
        config=config,
    )

    assert not _needs_portable_year_prompt(args, True)


def test_portable_app_filters_selected_year_before_triage(
    tmp_path: Path, monkeypatch
) -> None:
    calendar = tmp_path / "calendar.ics"
    calendar.write_text(
        "BEGIN:VCALENDAR\nVERSION:2.0\n"
        "BEGIN:VEVENT\nUID:old\nSUMMARY:Old meeting\n"
        "DTSTART:20250110T090000Z\nDTEND:20250110T100000Z\nEND:VEVENT\n"
        "BEGIN:VEVENT\nUID:new\nSUMMARY:New meeting\n"
        "DTSTART:20260510T090000Z\nDTEND:20260510T100000Z\nEND:VEVENT\n"
        "END:VCALENDAR\n",
        encoding="utf-8",
    )
    config = tmp_path / "config.toml"
    config.write_text(
        'timezone = "UTC"\nfriend = "test"\n'
        'shared_categories = ["career"]\n'
        '[category_rules]\ncareer = ["meeting"]\n',
        encoding="utf-8",
    )
    output = tmp_path / "out"
    overrides = tmp_path / "triaged-categories.csv"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(
        "gcal_analyser.cli._portable_arguments",
        lambda _argv: [
            "analyse",
            "--input",
            str(calendar),
            "--config",
            str(config),
            "--overrides",
            str(overrides),
            "--output-dir",
            str(output),
            "--no-triage",
        ],
    )
    monkeypatch.setattr(
        "gcal_analyser.cli._select_analysis_year", lambda _years: 2026
    )
    monkeypatch.setattr("gcal_analyser.cli.webbrowser.open", lambda _url: True)

    assert _available_analysis_years(calendar, config) == [2025, 2026]
    assert main() == 0
    summary = json.loads(
        (output / "wrapped-summary.json").read_text(encoding="utf-8")
    )
    assert summary["date_from"] == "2026-01-01"
    assert summary["date_to"] == "2026-12-31"
    assert summary["event_count"] == 1
    assert summary["excluded_event_count"] == 0


def test_duration_is_elapsed_before_timezone_display_conversion() -> None:
    item = CalendarEvent.from_dict(
        {
            "title": "DST crossing",
            "start": "2026-03-08T01:30:00-05:00",
            "end": "2026-03-08T03:30:00-04:00",
        }
    )
    assert item.duration_minutes == 60


def test_duration_is_displayed_as_whole_hours_and_minutes() -> None:
    assert format_duration(24_888) == "414 hours 48 minutes"
    assert format_duration(60) == "1 hour"
    assert format_duration(45) == "45 minutes"
    assert format_duration(0) == "0 minutes"


def test_all_day_events_are_counted_separately() -> None:
    item = CalendarEvent.from_dict(
        {"title": "Holiday", "start": "2026-05-01", "end": "2026-05-02"}
    )
    summary = build_summary([item], CONFIG)
    assert summary["all_day_event_count"] == 0
    assert summary["timed_event_hours"] == 0
    assert summary["excluded_event_count"] == 1


def test_uncategorized_events_are_excluded_from_summary_by_default() -> None:
    item = event(
        "Unmatched one-off",
        "2026-05-01T09:00:00Z",
        "2026-05-01T10:00:00Z",
    )
    summary = build_summary([item], CONFIG)
    assert summary["event_count"] == 0
    assert summary["excluded_event_count"] == 1
    assert summary["timed_event_minutes"] == 0


def test_summary_includes_activity_and_email_attendee_patterns() -> None:
    events = [
        CalendarEvent.from_google(
            {
                "id": event_id,
                "summary": "Planning meeting",
                "start": {"dateTime": start},
                "end": {"dateTime": end},
                "attendees": attendees,
            }
        )
        for event_id, start, end, attendees in (
            (
                "one",
                "2026-01-05T14:00:00+00:00",
                "2026-01-05T14:30:00+00:00",
                [{"email": "alex@example.com"}],
            ),
            (
                "two",
                "2026-01-06T14:00:00+00:00",
                "2026-01-06T14:30:00+00:00",
                [{"email": "alex@example.com"}],
            ),
            (
                "three",
                "2026-01-06T14:30:00+00:00",
                "2026-01-06T16:30:00+00:00",
                [
                    {"email": "alex@example.com"},
                    {"displayName": "Blair", "email": "blair@example.com"},
                ],
            ),
            (
                "four",
                "2026-01-06T15:00:00+00:00",
                "2026-01-06T17:00:00+00:00",
                [{"email": "blair@example.com"}],
            ),
        )
    ]

    summary = build_summary(
        events, {**CONFIG, "self_email": "blair@example.com"}
    )

    assert summary["activity_patterns"] == {
        "most_common_weekday": {"label": "Tuesday", "event_count": 3},
        "most_common_hour": {"label": "09:00", "event_count": 3},
        "most_common_window": {
            "label": "Morning (06:00–11:59)",
            "event_count": 4,
        },
    }
    assert summary["attendee_patterns"] == {
        "most_frequent": {"email": "alex@example.com", "event_count": 3},
        "most_time": {"email": "alex@example.com", "minutes": 180},
    }
    assert "alex@example.com" in render_html(summary)


def test_category_breakdown_contains_every_included_event_and_guest() -> None:
    events = [
        CalendarEvent.from_google(
            {
                "id": "meeting-one",
                "summary": "Team <meeting>",
                "start": {"dateTime": "2026-05-01T09:00:00Z"},
                "end": {"dateTime": "2026-05-01T10:00:00Z"},
                "attendees": [
                    {"displayName": "Alex & Sam", "email": "a@example.com"},
                    {"email": "guest@example.com"},
                ],
            }
        ),
        event(
            "Planning meeting", "2026-05-02T09:00:00Z", "2026-05-02T10:00:00Z"
        ),
    ]
    summary = build_summary(events, CONFIG)
    career = next(
        row for row in summary["categories"] if row["name"] == "Career"
    )
    assert len(career["events"]) == career["count"] == 2
    assert career["events"][0]["attendees"] == [
        "Alex & Sam <a@example.com>",
        "guest@example.com",
    ]
    page = render_html(summary)
    assert "Team &lt;meeting&gt;" in page
    assert "Alex &amp; Sam" in page
    assert "guest@example.com" in page
    assert "Planning meeting" in page
    assert "Show 2 events" in page
    assert page.index("Team &lt;meeting&gt;") < page.index("Planning meeting")


def test_synthetic_triage_fixture_imports_guest_and_unmatched_event() -> None:
    fixture = Path(__file__).parent / "fixtures" / "triage_smoke.json"
    events = import_events(fixture)
    assert len(events) == 2
    assert events[0].attendees == ("Example Guest <guest@example.com>",)
    summary = build_summary(events, CONFIG)
    assert summary["event_count"] == 1
    assert summary["excluded_event_count"] == 1


def test_override_takes_precedence_over_rules(tmp_path: Path) -> None:
    path = tmp_path / "overrides.csv"
    path.write_text(
        "event_key,title,category\nevent:planning-1,weekly planning,health\n",
        encoding="utf-8",
    )
    overrides = load_overrides(path, set(CONFIG["shared_categories"]))
    item = CalendarEvent.from_dict(
        {
            "id": "planning-1",
            "title": "Weekly Planning",
            "start": "2026-05-01T09:00:00Z",
            "end": "2026-05-01T10:00:00Z",
        }
    )
    category, source = assign_category(
        item,
        CONFIG["category_rules"],
        overrides.categories,
        set(CONFIG["shared_categories"]),
    )
    assert (category, source) == ("health", "override")


def test_overlaps_are_flagged_without_deduplicating_event_hours() -> None:
    items = [
        event(
            "Planning meeting", "2026-05-01T09:00:00Z", "2026-05-01T11:00:00Z"
        ),
        event("Team meeting", "2026-05-01T10:00:00Z", "2026-05-01T12:00:00Z"),
    ]
    summary = build_summary(items, CONFIG)
    assert summary["overlap_pair_count"] == 1
    assert summary["timed_event_hours"] == 4
    assert summary["categorized_event_hours"] == 4
    career = next(
        category
        for category in summary["categories"]
        if category["name"] == "Career"
    )
    assert career["count"] == 2
    assert career["hours"] == 4
    assert career["name"] == "Career"


def test_date_range_includes_overlapping_events_and_clips_timed_hours() -> None:
    config = {
        **CONFIG,
        "timezone": "UTC",
        "date_from": "2026-01-01",
        "date_to": "2026-12-31",
    }
    items = [
        event(
            "Planning meeting", "2024-12-31T23:30:00Z", "2026-01-01T00:30:00Z"
        ),
        event("Team meeting", "2026-01-01T08:00:00Z", "2026-01-01T09:00:00Z"),
        event(
            "Planning meeting", "2026-12-31T23:00:00Z", "2026-01-01T02:00:00Z"
        ),
        event(
            "Planning meeting", "2026-02-01T09:00:00Z", "2026-02-01T10:00:00Z"
        ),
    ]
    summary = build_summary(items, config)
    assert summary["event_count"] == 3
    assert summary["timed_event_hours"] == 2.5
    assert summary["date_from"] == "2026-01-01"
    assert summary["date_to"] == "2026-12-31"


def test_config_defaults_to_sydney_and_google_year_bounds_use_that_timezone(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text('shared_categories = ["career"]\n', encoding="utf-8")
    config = load_config(config_path)
    assert config["timezone"] == "Australia/Sydney"
    config.update(date_from="2026-01-01", date_to="2026-12-31")
    args = Namespace(
        year=None, date_from=None, date_to=None, time_min=None, time_max=None
    )
    assert _google_time_bounds(args, config) == (
        "2026-01-01T00:00:00+11:00",
        "2027-01-01T00:00:00+11:00",
    )


def test_html_and_summary_show_local_event_titles_and_guests() -> None:
    private_title = "Secret oncology appointment"
    recurring = CalendarEvent.from_dict(
        {
            "title": private_title,
            "start": "2026-05-01T09:00:00Z",
            "end": "2026-05-01T10:00:00Z",
            "recurring_event_id": "private-series-id",
            "attendees": ["Alex <alex@example.com>"],
        }
    )
    config = {
        **CONFIG,
        "category_rules": {
            **CONFIG["category_rules"],
            "health": ["oncology"],
        },
    }
    summary = build_summary([recurring], config)
    serialized = json.dumps(summary)
    html = render_html(summary)
    assert private_title in serialized
    assert private_title in html
    assert "Alex &lt;alex@example.com&gt;" in html
    assert "Event type 1" not in html
    assert 'data-view="count" aria-pressed="true"' in html
    assert 'data-view="minutes" aria-pressed="false"' in html
    assert 'data-count="1" data-minutes="60"' in html
    assert "1 hour" in html
    long_summary = {**summary, "timed_event_minutes": 24_888}
    assert "414 hours 48 minutes" in render_html(long_summary)
    assert "#CCCCFF" in html and "#A3A3CC" in html


def test_triage_page_shows_titles_dates_and_misc_option() -> None:
    private_title = "Project <Planning>"
    item = CalendarEvent.from_dict(
        {
            "title": private_title,
            "start": "2026-05-01T09:00:00Z",
            "end": "2026-05-01T10:00:00Z",
            "recurring_event_id": "series-1",
        }
    )
    page = render_triage_html([item], CONFIG)
    assert "Project <Planning>" not in page
    assert "Project \\u003cPlanning\\u003e" in page
    assert '"normalized_title": "project planning"' in page
    assert '"datetimes": ["Fri 01 May 2026, 05:00"]' in page
    assert "Proceed to summary analysis" in page
    assert ".needs-category select" in page
    assert 'id="triage-categories"' in page
    assert 'src="/triage.js"' in page


def test_triage_javascript_is_a_separate_asset() -> None:
    script = (
        Path(__file__).parents[1] / "src" / "gcal_analyser" / "triage.js"
    ).read_text(encoding="utf-8")
    assert "__CATEGORIES__" not in script
    assert "triage-categories" in script
    assert "select.disabled = isExcluded" in script
    assert "select.disabled = excludeCheckbox.checked" in script
    assert "select.classList.toggle('needs-review', !select.value" in script
    assert "row.classList.toggle('needs-category'" in script
    assert "fetch('/complete'" in script
    assert "const excluded = new Set();" in script
    assert ".filter((entry) => !entry.suggested_category)" not in script
    assert "const finalExcluded = new Set" in script
    assert ".filter((entry) => !assignments.get(entry.event_key))" in script


def test_triage_entries_are_time_ordered_and_keep_rule_assigned_items() -> None:
    items = [
        event(
            "Later appointment", "2026-04-12T09:00:00Z", "2026-04-12T10:00:00Z"
        ),
        event(
            "Planning meeting", "2026-01-03T09:00:00Z", "2026-01-03T10:00:00Z"
        ),
        event(
            "Earlier appointment",
            "2026-01-01T09:00:00Z",
            "2026-01-01T10:00:00Z",
        ),
    ]
    page = render_triage_html(items, CONFIG)
    earlier_position = page.index('"title": "Earlier appointment"')
    planning_position = page.index('"title": "Planning meeting"')
    later_position = page.index('"title": "Later appointment"')
    assert earlier_position < planning_position < later_position
    assert '"suggested_category": "career"' in page
    assert '"title": "Later appointment"' in page


def test_same_title_standalone_events_keep_independent_manual_decisions(
    tmp_path: Path,
) -> None:
    first = CalendarEvent.from_dict(
        {
            "id": "same-title-1",
            "title": "Planning meeting",
            "start": "2026-01-10T09:00:00Z",
            "end": "2026-01-10T10:00:00Z",
        }
    )
    second = CalendarEvent.from_dict(
        {
            "id": "same-title-2",
            "title": "Planning meeting",
            "start": "2026-01-11T09:00:00Z",
            "end": "2026-01-11T10:00:00Z",
        }
    )
    overrides_path = tmp_path / "overrides.csv"
    overrides_path.write_text(
        "event_key,title,category,exclude\n"
        f"{first.override_key},planning meeting,health,false\n"
        f"{second.override_key},planning meeting,family,false\n",
        encoding="utf-8",
    )
    overrides = load_overrides(
        overrides_path,
        set(CONFIG["shared_categories"]) | {"misc"},
    )

    report = render_triage_html([second, first], CONFIG, overrides)
    assert report.count('"title": "Planning meeting"') == 2
    assert f'"event_key": "{first.override_key}"' in report
    assert f'"event_key": "{second.override_key}"' in report
    assert report.count('"excluded": false') == 2
    assert '"suggested_category": "health"' in report
    assert '"suggested_category": "family"' in report

    summary = build_summary([first, second], CONFIG, overrides)
    assert summary["event_count"] == 2
    assert summary["excluded_event_count"] == 0
    health = next(
        category
        for category in summary["categories"]
        if category["name"] == "Health"
    )
    family = next(
        category
        for category in summary["categories"]
        if category["name"] == "Family"
    )
    assert health["count"] == 1
    assert family["count"] == 1


def test_unassigned_events_are_counted_before_exclusion() -> None:
    summary = build_summary(
        [
            CalendarEvent.from_dict(
                {
                    "id": "unassigned-1",
                    "title": "Unmatched appointment",
                    "start": "2026-05-01T09:00:00Z",
                    "end": "2026-05-01T10:00:00Z",
                }
            )
        ],
        CONFIG,
    )

    assert summary["event_count"] == 0
    assert summary["excluded_event_count"] == 1
    assert summary["uncategorized_event_count"] == 1
    assert summary["uncategorized_event_minutes"] == 60
    assert "Uncategorized: 1 event · 1 hour" in render_html(summary)


def test_misc_override_is_valid_and_used_in_summary(tmp_path: Path) -> None:
    path = tmp_path / "overrides.csv"
    path.write_text(
        "event_key,title,category\nevent:errand-1,random errand,misc\n",
        encoding="utf-8",
    )
    overrides = load_overrides(
        path, set(CONFIG["shared_categories"]) | {"misc"}
    )
    summary = build_summary(
        [
            CalendarEvent.from_dict(
                {
                    "id": "errand-1",
                    "title": "Random errand",
                    "start": "2026-05-01T09:00:00Z",
                    "end": "2026-05-01T10:00:00Z",
                }
            )
        ],
        CONFIG,
        overrides,
    )
    misc = next(
        category
        for category in summary["categories"]
        if category["name"] == "Misc"
    )
    assert misc["count"] == 1
    assert misc["minutes"] == 60


def test_excluded_event_identity_is_omitted_and_counted(
    tmp_path: Path,
) -> None:
    path = tmp_path / "overrides.csv"
    path.write_text(
        "event_key,title,category,exclude\n"
        "event:excluded-1,planning meeting,career,true\n",
        encoding="utf-8",
    )
    overrides = load_overrides(
        path, set(CONFIG["shared_categories"]) | {"misc"}
    )
    events = [
        CalendarEvent.from_dict(
            {
                "id": "excluded-1",
                "title": "Planning meeting",
                "start": "2026-05-01T09:00:00Z",
                "end": "2026-05-01T10:00:00Z",
            }
        ),
        CalendarEvent.from_dict(
            {
                "id": "included-same-title",
                "title": "Planning meeting",
                "start": "2026-05-02T09:00:00Z",
                "end": "2026-05-02T10:00:00Z",
            }
        ),
        event("Budget meeting", "2026-05-03T09:00:00Z", "2026-05-03T10:00:00Z"),
    ]
    summary = build_summary(events, CONFIG, overrides)
    assert summary["event_count"] == 2
    assert summary["excluded_event_count"] == 1
    assert summary["timed_event_hours"] == 2
    report = render_html(summary)
    assert "events excluded in triage" in report
    assert ">2</div>" in report


def test_triage_keeps_excluded_titles_visible_and_marks_csv_state(
    tmp_path: Path,
) -> None:
    path = tmp_path / "overrides.csv"
    path.write_text(
        "event_key,title,category,exclude\n"
        "event:triage-1,planning meeting,career,true\n",
        encoding="utf-8",
    )
    overrides = load_overrides(
        path, set(CONFIG["shared_categories"]) | {"misc"}
    )
    item = CalendarEvent.from_dict(
        {
            "id": "triage-1",
            "title": "Planning meeting",
            "start": "2026-05-01T09:00:00Z",
            "end": "2026-05-01T10:00:00Z",
        }
    )
    page = render_triage_html([item], CONFIG, overrides)
    assert "Planning meeting" in page
    assert '"excluded": false' in page
    assert '"initial_category": ""' in page
    assert "Proceed to summary analysis" in page


def test_title_keyed_override_csv_is_rejected_with_migration_guidance(
    tmp_path: Path,
) -> None:
    path = tmp_path / "old-overrides.csv"
    path.write_text(
        "title,category\nplanning meeting,career\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="must use event_key"):
        load_overrides(path, set(CONFIG["shared_categories"]) | {"misc"})


def test_recurring_series_shares_one_identity_key() -> None:
    first = CalendarEvent.from_dict(
        {
            "id": "series-instance-1",
            "title": "Weekly planning",
            "start": "2026-01-01T09:00:00Z",
            "end": "2026-01-01T10:00:00Z",
            "recurringEventId": "series-1",
        }
    )
    second = CalendarEvent.from_dict(
        {
            "id": "series-instance-2",
            "title": "Weekly planning",
            "start": "2026-01-08T09:00:00Z",
            "end": "2026-01-08T10:00:00Z",
            "recurringEventId": "series-1",
        }
    )
    assert first.override_key == second.override_key == "series:series-1"
    page = render_triage_html([first, second], CONFIG)
    assert page.count('"event_key": "series:series-1"') == 1
    assert '"label": "Thu 01 Jan 2026, 04:00"' in page
    assert '"label": "Thu 08 Jan 2026, 04:00"' in page


def test_ics_import_and_cli_end_to_end(tmp_path: Path, monkeypatch) -> None:
    # Keep the mock browser, import fixture and report checks in one workflow.
    # pylint: disable=too-many-locals,too-many-statements
    opened_pages: list[str] = []
    ics = tmp_path / "calendar.ics"
    ics.write_text(
        "BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\n"
        "UID:evt-1\nSUMMARY:Project meeting\n"
        "DTSTART:20260501T090000Z\nDTEND:20260501T100000Z\n"
        "ATTENDEE;CN=Example Guest:mailto:guest@example.com\n"
        "END:VEVENT\nBEGIN:VEVENT\n"
        "UID:evt-2\nSUMMARY:Unmatched one-off\n"
        "DTSTART:20260502T110000Z\nDTEND:20260502T120000Z\n"
        "END:VEVENT\nEND:VCALENDAR\n",
        encoding="utf-8",
    )
    imported = import_events(ics)
    assert len(imported) == 2
    project_event = next(
        item for item in imported if item.title == "Project meeting"
    )
    unmatched_event = next(
        item for item in imported if item.title == "Unmatched one-off"
    )
    assert project_event.duration_minutes == 60
    assert project_event.attendees == ("Example Guest <guest@example.com>",)
    assert unmatched_event.duration_minutes == 60

    def submit_triage(url: str) -> bool:
        opened_pages.append(url)
        with urlopen(url) as response:
            triage_html = response.read().decode("utf-8")
        assert "Proceed to summary analysis" in triage_html
        assert 'src="/triage.js"' in triage_html
        with urlopen(url + "triage.js") as response:
            assert "fetch('/complete'" in response.read().decode("utf-8")
        payload = {
            "categories": {
                project_event.override_key: "friends",
                unmatched_event.override_key: "",
            },
            "excluded": [unmatched_event.override_key],
            "changed": [project_event.override_key],
        }
        request = Request(
            url + "complete",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request) as response:
            assert response.status == 200
        return True

    def open_page(url: str) -> bool:
        if url.startswith("http://127.0.0.1:"):
            return submit_triage(url)
        opened_pages.append(url)
        return True

    monkeypatch.setattr("gcal_analyser.triage.webbrowser.open", open_page)

    config = tmp_path / "config.toml"
    config.write_text(
        'timezone = "UTC"\nfriend = "test"\n'
        "fragmented_day_event_threshold = 2\n"
        'shared_categories = ["career", "friends"]\n'
        '[category_rules]\ncareer = ["meeting"]\n',
        encoding="utf-8",
    )
    output = tmp_path / "out"
    overrides_path = tmp_path / "categories.csv"
    assert (
        main(
            [
                "analyse",
                "--input",
                str(ics),
                "--config",
                str(config),
                "--overrides",
                str(overrides_path),
                "--output-dir",
                str(output),
                "--year",
                "2026",
            ]
        )
        == 0
    )
    summary = json.loads(
        (output / "wrapped-summary.json").read_text(encoding="utf-8")
    )
    assert summary["event_count"] == 1
    assert summary["excluded_event_count"] == 1
    assert summary["categorized_event_hours"] == 1
    friends = next(
        item for item in summary["categories"] if item["name"] == "Friends"
    )
    assert friends["count"] == 1
    assert summary["date_from"] == "2026-01-01"
    assert summary["date_to"] == "2026-12-31"
    assert "Project meeting" in (output / "wrapped.html").read_text(
        encoding="utf-8"
    )
    assert "Example Guest" in (output / "wrapped.html").read_text(
        encoding="utf-8"
    )
    with (output / "wrapped-events.csv").open(
        newline="", encoding="utf-8"
    ) as stream:
        event_rows = list(csv.DictReader(stream))
    assert event_rows == [
        {
            "category": "Friends",
            "title": "Project meeting",
            "when": "Fri 01 May 2026, 09:00",
            "duration_minutes": "60",
            "all_day": "false",
            "recurring": "false",
            "attendees": "Example Guest <guest@example.com>",
        }
    ]
    assert not (tmp_path / ".gcal-analyser").exists()
    assert not (output / "triage.html").exists()
    assert overrides_path.is_file()
    persisted = overrides_path.read_text(encoding="utf-8")
    assert "event_key,title,category,exclude" in persisted
    assert project_event.override_key in persisted
    assert ",friends,false" in persisted
    assert len(opened_pages) == 2
    assert opened_pages[0].startswith("http://127.0.0.1:")
    assert opened_pages[1].endswith("/wrapped.html")

    no_triage_output = tmp_path / "without-triage"
    assert (
        main(
            [
                "analyse",
                "--input",
                str(ics),
                "--config",
                str(config),
                "--overrides",
                str(overrides_path),
                "--output-dir",
                str(no_triage_output),
                "--year",
                "2026",
                "--no-triage",
            ]
        )
        == 0
    )
    assert not (no_triage_output / "triage.html").exists()
    assert len(opened_pages) == 3
    assert opened_pages[2].endswith("/wrapped.html")


def test_google_shaped_json_import_preserves_recurring_series(
    tmp_path: Path,
) -> None:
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
