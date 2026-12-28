"""Generate a local page for reviewing calendar event categories."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import threading
from typing import Any, cast
from zoneinfo import ZoneInfo
import webbrowser

from gcal_analyser.analytics import _filter_to_date_range
from gcal_analyser.categorize import (
    CategoryOverrides,
    assign_category,
    display_category,
    normalize_title,
    save_overrides,
)
from gcal_analyser.models import CalendarEvent
from gcal_analyser.resources import package_text
from gcal_analyser.theme import SHARED_THEME_CSS


@dataclass(frozen=True, slots=True)
class _TriageOptions:
    """Settings shared while creating entries for a single triage report."""

    zone: ZoneInfo
    rules: dict[str, list[str]]
    overrides: CategoryOverrides
    categories: set[str]


_STYLES = (
    SHARED_THEME_CSS
    + """
* { box-sizing: border-box; }
body {
  margin: 0;
  min-height: 100vh;
  background:
    radial-gradient(circle at 82% 6%, var(--canvas-glow) 0, transparent 32%),
    linear-gradient(145deg,
      var(--canvas-start), var(--canvas-middle) 58%, var(--canvas-end));
  color: var(--ink);
  font: 16px/1.5 system-ui, sans-serif;
}
main { max-width: 1050px; margin: auto; padding: clamp(20px, 5vw, 60px); }
h1 {
  margin: 16px 0;
  color: var(--indigo);
  font-size: clamp(2.4rem, 7vw, 5rem);
  letter-spacing: -.06em;
  line-height: 1;
}
p { color: var(--muted); }
.notice {
  margin: 24px 0;
  padding: 16px 18px;
  border: 1px solid var(--purple-border);
  border-radius: 16px;
  background: var(--purple-surface);
  color: var(--indigo);
}
.toolbar {
  display: flex;
  align-items: center;
  gap: 12px 16px;
  flex-wrap: wrap;
  margin: 24px 0;
}
button {
  flex-shrink: 0;
  padding: 12px 20px;
  border: 0;
  border-radius: 999px;
  background: var(--violet);
  color: white;
  font: inherit;
  font-weight: 800;
  cursor: pointer;
}
button:focus-visible, select:focus-visible {
  outline: 3px solid var(--violet);
  outline-offset: 2px;
}
.progress { color: var(--muted); }
.year-picker {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin: 24px 0 12px;
}
.year-picker button, .month-card {
  border: 1px solid var(--purple-border);
  background: var(--paper-surface);
  color: var(--ink);
}
.year-picker button[aria-pressed="true"], .month-card[aria-pressed="true"] {
  border-color: var(--violet);
  background: var(--violet);
  color: white;
}
.month-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin: 12px 0 32px;
}
.month-card {
  display: grid;
  min-height: 104px;
  align-content: space-between;
  justify-items: start;
  border-radius: 16px;
  text-align: left;
}
.month-card strong { color: var(--indigo); font-size: 1.1rem; }
.month-card span { color: var(--muted); font-size: .85rem; font-weight: 500; }
.month-card[aria-pressed="true"] strong,
.month-card[aria-pressed="true"] span { color: white; }
.month-heading { margin: 32px 0 12px; color: var(--indigo); }
.month-empty { padding: 24px 0; color: var(--muted); }
.table-wrap {
  overflow-x: auto;
  border: 1px solid var(--purple-border);
  border-radius: 18px;
  background: var(--paper-surface);
  box-shadow: 0 18px 45px var(--purple-shadow);
}
table { width: 100%; min-width: 760px; border-collapse: collapse; }
th, td {
  padding: 14px 16px;
  border-bottom: 1px solid var(--lavender-line);
  text-align: left;
}
th {
  color: var(--muted);
  font-size: .78rem;
  letter-spacing: .1em;
  text-transform: uppercase;
}
td.title { max-width: 380px; color: var(--ink); font-weight: 700; }
td small { display: block; color: var(--muted); font-weight: 400; }
.excluded-row td { opacity: .6; }
.needs-category select { border-color: #bd9135; background: var(--gold-surface);
  color: var(--gold-ink); }
.needs-category td.title { border-left: 5px solid var(--gold-border);
  background: color-mix(in srgb, var(--gold-surface) 55%, white); }
.exclude-control {
  width: 20px;
  min-width: 20px;
  height: 20px;
  accent-color: var(--lavender);
}
.dates { min-width: 210px; max-height: 120px; overflow: auto; }
.dates div { padding: 2px 0; white-space: nowrap; }
select {
  width: 100%;
  min-width: 180px;
  padding: 10px 12px;
  border: 1px solid var(--mist);
  border-radius: 10px;
  background: var(--purple-surface);
  color: var(--ink);
  font: inherit;
}
option { background: var(--paper-surface); color: var(--ink); }
select.needs-review { border-color: #bd9135; background: var(--gold-surface);
  color: var(--gold-ink); font-weight: 700; }
.empty { padding: 32px; color: var(--mist); text-align: center; }
@media (max-width: 700px) {
  .month-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@media (max-width: 460px) {
  .month-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
"""
)


class _ReviewHTTPServer(HTTPServer):
    """Loopback-only server that receives triage decisions once."""

    def __init__(
        self,
        page_html: str,
        event_keys: set[str],
        categories: set[str],
    ) -> None:
        self.page_html = page_html
        self.script_text = package_text("triage.js")
        self.event_keys = event_keys
        self.categories = categories
        self.completed = threading.Event()
        self.submission: dict[str, Any] | None = None
        super().__init__(("127.0.0.1", 0), _ReviewRequestHandler)


class _ReviewRequestHandler(BaseHTTPRequestHandler):
    """Serve the review page and validate its local completion submission."""

    def do_GET(self) -> None:  # pylint: disable=invalid-name
        """Serve the self-contained page from this one-run local session."""
        server = cast(_ReviewHTTPServer, self.server)
        if self.path == "/triage.js":
            self._send_body(
                200,
                server.script_text,
                "text/javascript; charset=utf-8",
            )
            return
        if self.path != "/":
            self.send_error(404)
            return
        self._send_body(200, server.page_html, "text/html; charset=utf-8")

    def do_POST(self) -> None:  # pylint: disable=invalid-name
        """Accept and validate the final category/exclusion choices."""
        server = cast(_ReviewHTTPServer, self.server)
        if self.path != "/complete":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1_000_000:
                raise ValueError("Invalid review submission size.")
            payload = json.loads(self.rfile.read(length))
            submission = self._validate_submission(payload, server)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._send_body(400, str(exc), "text/plain; charset=utf-8")
            return

        server.submission = submission
        server.completed.set()
        self._send_body(
            200,
            "<!doctype html><title>Review saved</title>"
            "<p>Review saved. Summary is generating; "
            "you may close this page.</p>",
            "text/html; charset=utf-8",
        )

    def log_message(self, format: str, *args: object) -> None:
        """Avoid writing local event-review requests to the terminal log."""

    def _send_body(self, status: int, body: str, content_type: str) -> None:
        encoded = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    @staticmethod
    def _validate_submission(
        payload: Any,
        server: _ReviewHTTPServer,
    ) -> dict[str, Any]:
        return validate_review_submission(
            payload, server.event_keys, server.categories
        )


def validate_review_submission(
    payload: Any,
    event_keys: set[str],
    categories: set[str],
) -> dict[str, Any]:
    """Validate and normalize a category-review submission."""
    if not isinstance(payload, dict):
        raise ValueError("The review submission must be an object.")
    category_choices = payload.get("categories")
    excluded = payload.get("excluded")
    changed = payload.get("changed")
    if not isinstance(category_choices, dict):
        raise ValueError("The submission is missing category choices.")
    if not isinstance(excluded, list) or not isinstance(changed, list):
        raise ValueError("The submission is missing review decisions.")
    if set(category_choices) != event_keys:
        raise ValueError("The submitted event keys do not match this review.")
    if not set(excluded).issubset(event_keys):
        raise ValueError("The submission contains an unknown excluded event.")
    if not set(changed).issubset(event_keys):
        raise ValueError("The submission contains an unknown changed event.")
    for event_key, category in category_choices.items():
        if not isinstance(category, str):
            raise ValueError("Each category choice must be text.")
        if category and category not in categories:
            raise ValueError(f"Unknown category: {category}")
        if not category and event_key not in excluded:
            raise ValueError(
                "Choose a category or exclude each unclassified event."
            )
    return {
        "categories": category_choices,
        "excluded": set(excluded),
        "changed": set(changed),
    }


def _event_datetime(event: CalendarEvent, zone: ZoneInfo) -> str:
    """Format an event's start date/time for the local review page."""
    if event.all_day:
        return event.start.date().strftime("%a %d %b %Y")
    return event.start.astimezone(zone).strftime("%a %d %b %Y, %H:%M")


def _event_occurrence(event: CalendarEvent, zone: ZoneInfo) -> dict[str, str]:
    """Return local month, sort key, and display label for one occurrence."""
    local_start = event.start if event.all_day else event.start.astimezone(zone)
    return {
        "month": local_start.strftime("%Y-%m"),
        "sort": event.start.isoformat(),
        "label": _event_datetime(event, zone),
    }


def _triage_entry(
    title_group: list[CalendarEvent],
    normalized_title: str,
    options: _TriageOptions,
) -> dict[str, Any]:
    representative = title_group[0]
    category, source = assign_category(
        representative,
        options.rules,
        options.overrides.categories,
        options.categories,
    )
    durations = [
        event.duration_minutes
        for event in title_group
        if event.duration_minutes is not None
    ]
    average_minutes = round(sum(durations) / len(durations)) if durations else 0
    explicitly_excluded = (
        representative.override_key in options.overrides.excluded_keys
    )
    return {
        "title": representative.title,
        "event_key": representative.override_key,
        "normalized_title": normalized_title,
        "datetimes": [
            _event_datetime(event, options.zone)
            for event in sorted(title_group, key=lambda item: item.start)
        ],
        "occurrences": [
            _event_occurrence(event, options.zone)
            for event in sorted(title_group, key=lambda item: item.start)
        ],
        "average_minutes": average_minutes,
        "recurring": any(event.recurring_event_id for event in title_group),
        "all_day": all(event.all_day for event in title_group),
        "suggested_category": category,
        "suggested_label": display_category(category) if category else None,
        "initial_category": "" if explicitly_excluded else category,
        "excluded": False,
        "source": source,
    }


def _triage_payload(
    events: list[CalendarEvent],
    config: dict[str, Any],
    overrides: CategoryOverrides,
) -> dict[str, Any]:
    zone = ZoneInfo(config.get("timezone", "Australia/Sydney"))
    date_from = config.get("date_from")
    date_to = config.get("date_to")
    events = _filter_to_date_range(
        events,
        zone,
        date.fromisoformat(date_from) if date_from else None,
        date.fromisoformat(date_to) if date_to else None,
    )
    event_groups: dict[str, list[CalendarEvent]] = defaultdict(list)
    for event in events:
        if event.status != "cancelled" and event.end >= event.start:
            event_groups[event.override_key].append(event)

    options = _TriageOptions(
        zone=zone,
        rules=config.get("category_rules", {}),
        overrides=overrides,
        categories=set(config["shared_categories"]) | {"misc"},
    )
    entries = [
        _triage_entry(group, normalize_title(group[0].title), options)
        for _event_key, group in sorted(event_groups.items())
    ]
    entries.sort(key=lambda entry: entry["occurrences"][0]["sort"])
    month_keys = _month_keys(config, entries)
    return {
        "entries": entries,
        "months": month_keys,
        "year": int(config.get("date_from", f"{date.today().year}-01-01")[:4]),
        "config": {
            "shared_categories": list(config["shared_categories"]),
            "category_rules": dict(config.get("category_rules", {})),
            "timezone": str(config.get("timezone", "Australia/Sydney")),
            "fragmented_day_event_threshold": int(
                config.get("fragmented_day_event_threshold", 8)
            ),
            "calendar_ids": list(config.get("calendar_ids", ["primary"])),
        },
    }


def _month_keys(
    config: dict[str, Any], entries: list[dict[str, Any]]
) -> list[str]:
    """Build every month key in the date range or represented event years."""
    configured_start = config.get("date_from")
    configured_end = config.get("date_to")
    event_months = [
        occurrence["month"]
        for entry in entries
        for occurrence in entry["occurrences"]
    ]
    start_year = (
        date.fromisoformat(configured_start).year
        if configured_start
        else min(
            (int(month[:4]) for month in event_months),
            default=date.today().year,
        )
    )
    end_year = (
        date.fromisoformat(configured_end).year
        if configured_end
        else max(
            (int(month[:4]) for month in event_months),
            default=start_year,
        )
    )
    if start_year > end_year:
        raise ValueError("The triage start year must not follow the end year.")
    return [
        f"{year:04d}-{month:02d}"
        for year in range(start_year, end_year + 1)
        for month in range(1, 13)
    ]


def render_triage_html(
    events: list[CalendarEvent],
    config: dict[str, Any],
    overrides: CategoryOverrides | None = None,
) -> str:
    """Build an interactive local review page containing raw event titles."""
    if overrides is None:
        overrides = CategoryOverrides({}, frozenset())
    payload = _triage_payload(events, config, overrides)
    safe_data = (
        json.dumps(payload, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    category_options = json.dumps(
        [
            {"value": category, "label": display_category(category)}
            for category in config["shared_categories"]
        ]
        + [{"value": "misc", "label": "Misc"}],
        ensure_ascii=False,
    )
    safe_categories = (
        category_options.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    html_parts = [
        "<!doctype html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        "<title>Review calendar categories</title>",
        f"<style>{_STYLES}</style>",
        "</head>",
        "<body><main>",
        '<div class="eyebrow">Manual review</div>',
        "<h1>Give your events<br>a category.</h1>",
        "<p><strong>Auto rules</strong> produce preselected category "
        "suggestions. Confirm or change them here; unmatched events stay in "
        "Choose category with Exclude unchecked and are omitted if left blank. "
        "Your reviewed choices are saved before summary generation.</p>",
        "<p>Every event type is shown, including ones already assigned by "
        "rules or overrides. Choose a month to review its events "
        "in date order.</p>",
        '<div class="notice"><strong>Private page:</strong> this review '
        "includes raw calendar titles and timestamps. Keep it local and do not "
        "share or publish this file.</div>",
        '<div class="toolbar">',
        '<button id="proceed" type="button">'
        "Proceed to summary analysis</button>",
        '<span class="progress" id="progress" aria-live="polite"></span>',
        "</div>",
        '<div class="year-picker" id="years" aria-label="Choose a year"></div>',
        '<div class="month-grid" id="months" '
        'aria-label="Choose a month"></div>',
        '<h2 class="month-heading" id="month-heading"></h2>',
        '<div class="table-wrap"><table>',
        "<thead><tr><th>Event title</th><th>When</th>",
        "<th>Average duration</th><th>Series</th>"
        "<th>Exclude</th><th>Category</th></tr></thead>",
        '<tbody id="rows"></tbody></table>',
        '<div class="month-empty" id="month-empty" hidden>',
        "No events in this selected period.</div></div>",
        '<script id="triage-data" type="application/json">',
        safe_data,
        "</script>",
        '<script id="triage-categories" type="application/json">',
        safe_categories,
        "</script>",
        '<script src="/triage.js" type="module"></script>',
        "</main></body></html>",
    ]
    return "\n".join(html_parts)


def write_triage_html(
    events: list[CalendarEvent],
    config: dict[str, Any],
    overrides: CategoryOverrides,
    path: Path,
) -> Path:
    """Write the private category review page to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        render_triage_html(events, config, overrides), encoding="utf-8"
    )
    return path


def _serve_review_page(
    page_html: str,
    event_keys: set[str],
    categories: set[str],
) -> tuple[dict[str, Any], str]:
    """Open the review in a browser and wait for its validated submission."""
    server = _ReviewHTTPServer(page_html, event_keys, categories)
    host, port = server.server_address
    review_url = f"http://{host}:{port}/"
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        webbrowser.open(review_url)
        print(f"Review calendar categories at {review_url}")
        if not server.completed.wait(timeout=3600):
            raise RuntimeError(
                "Triage review timed out before summary continuation."
            )
        if server.submission is None:
            raise RuntimeError(
                "Triage ended without a validated review submission."
            )
        return server.submission, review_url
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=5)


def merge_review_decisions(
    overrides: CategoryOverrides,
    event_keys: set[str],
    submission: dict[str, Any],
) -> CategoryOverrides:
    """Merge changed categories and all current exclusion choices."""
    category_decisions = dict(overrides.categories)
    for event_key in submission["changed"]:
        category = submission["categories"][event_key]
        if category:
            category_decisions[event_key] = category
        else:
            category_decisions.pop(event_key, None)
    excluded_keys = set(overrides.excluded_keys)
    excluded_keys.difference_update(event_keys)
    excluded_keys.update(submission["excluded"])
    return CategoryOverrides(
        categories=category_decisions,
        excluded_keys=frozenset(excluded_keys),
    )


def run_interactive_triage(
    events: list[CalendarEvent],
    config: dict[str, Any],
    overrides: CategoryOverrides,
    overrides_path: Path,
) -> tuple[CategoryOverrides, str]:
    """Open local triage, persist decisions, and resume after user proceeds."""
    payload = _triage_payload(events, config, overrides)
    entries = payload["entries"]
    event_keys = {entry["event_key"] for entry in entries}
    title_by_key = {entry["event_key"]: entry["title"] for entry in entries}
    categories = set(config["shared_categories"]) | {"misc"}
    submission, review_url = _serve_review_page(
        render_triage_html(events, config, overrides), event_keys, categories
    )
    reviewed_overrides = merge_review_decisions(
        overrides, event_keys, submission
    )
    save_overrides(overrides_path, reviewed_overrides, title_by_key)
    return reviewed_overrides, review_url
