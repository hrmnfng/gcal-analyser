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


@dataclass(frozen=True, slots=True)
class _TriageOptions:
    """Settings shared while creating entries for a single triage report."""

    zone: ZoneInfo
    rules: dict[str, list[str]]
    overrides: CategoryOverrides
    categories: set[str]


_STYLES = """
:root {
  --lavender: #CCCCFF;
  --mist: #A3A3CC;
  --violet: #5C5C99;
  --indigo: #292966;
  --white: #fff;
  --black: #11111f;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  min-height: 100vh;
  background: linear-gradient(145deg, var(--indigo), #20204f 70%, var(--black));
  color: var(--white);
  font: 16px/1.5 system-ui, sans-serif;
}
main { max-width: 1050px; margin: auto; padding: clamp(20px, 5vw, 60px); }
h1 {
  margin: 16px 0;
  color: var(--lavender);
  font-size: clamp(2.4rem, 7vw, 5rem);
  letter-spacing: -.06em;
  line-height: 1;
}
p { color: var(--mist); }
.notice {
  margin: 24px 0;
  padding: 16px 18px;
  border: 1px solid var(--lavender);
  border-radius: 16px;
  background: #CCCCFF18;
  color: var(--lavender);
}
.toolbar { display: flex; gap: 16px; flex-wrap: wrap; margin: 24px 0; }
button {
  padding: 12px 20px;
  border: 0;
  border-radius: 999px;
  background: var(--lavender);
  color: var(--indigo);
  font: inherit;
  font-weight: 800;
  cursor: pointer;
}
button:focus-visible, select:focus-visible {
  outline: 3px solid var(--mist);
  outline-offset: 2px;
}
.progress { color: var(--mist); }
.year-picker {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin: 24px 0 12px;
}
.year-picker button, .month-card {
  border: 1px solid var(--violet);
  background: #292966cc;
  color: var(--white);
}
.year-picker button[aria-pressed="true"], .month-card[aria-pressed="true"] {
  border-color: var(--lavender);
  background: var(--violet);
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
.month-card strong { color: var(--lavender); font-size: 1.1rem; }
.month-card span { color: var(--mist); font-size: .85rem; font-weight: 500; }
.month-heading { margin: 32px 0 12px; color: var(--lavender); }
.month-empty { padding: 24px 0; color: var(--mist); }
.table-wrap {
  overflow-x: auto;
  border: 1px solid var(--violet);
  border-radius: 18px;
  background: #292966cc;
}
table { width: 100%; min-width: 760px; border-collapse: collapse; }
th, td {
  padding: 14px 16px;
  border-bottom: 1px solid #CCCCFF24;
  text-align: left;
}
th {
  color: var(--mist);
  font-size: .78rem;
  letter-spacing: .1em;
  text-transform: uppercase;
}
td.title { max-width: 380px; color: var(--white); font-weight: 700; }
td small { display: block; color: var(--mist); font-weight: 400; }
.excluded-row td { opacity: .6; }
.exclude-control { width: 20px; min-width: 20px; height: 20px; accent-color: #CCCCFF; }
.dates { min-width: 210px; max-height: 120px; overflow: auto; }
.dates div { padding: 2px 0; white-space: nowrap; }
select {
  width: 100%;
  min-width: 180px;
  padding: 10px 12px;
  border: 1px solid var(--mist);
  border-radius: 10px;
  background: var(--indigo);
  color: var(--white);
  font: inherit;
}
option { background: var(--indigo); color: var(--white); }
.empty { padding: 32px; color: var(--mist); text-align: center; }
@media (max-width: 700px) {
  .month-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@media (max-width: 460px) {
  .month-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
"""

_TRIAGE_SCRIPT = """
const payload = JSON.parse(
  document.querySelector('#triage-data').textContent
);
const entries = payload.entries;
const months = payload.months;
const categories = __CATEGORIES__;
const tbody = document.querySelector('#rows');
const monthGrid = document.querySelector('#months');
const yearPicker = document.querySelector('#years');
const monthHeading = document.querySelector('#month-heading');
const monthEmpty = document.querySelector('#month-empty');
const changedCategories = new Set();
const assignments = new Map(
  entries.map((entry) => [entry.event_key, entry.suggested_category || ''])
);
const excluded = new Set(
  entries
    .filter((entry) => entry.excluded || !entry.suggested_category)
    .map((entry) => entry.event_key)
);
const monthNames = [
  'January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December'
];
const years = [...new Set(months.map((month) => month.slice(0, 4)))];
let activeYear = years[years.length - 1] || String(new Date().getFullYear());
let activeMonth = '';

function formatDuration(minutes) {
  if (!minutes) return 'All day / not timed';
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  const parts = [];
  if (hours) parts.push(`${hours} hour${hours === 1 ? '' : 's'}`);
  if (rest || !hours) parts.push(`${rest} minute${rest === 1 ? '' : 's'}`);
  return parts.join(' ');
}

function entriesForMonth(month) {
  return entries
    .map((entry) => ({
      ...entry,
      monthOccurrences: entry.occurrences.filter(
        (occurrence) => occurrence.month === month
      )
    }))
    .filter((entry) => entry.monthOccurrences.length)
    .sort((left, right) => {
      const leftStart = left.monthOccurrences[0].sort;
      const rightStart = right.monthOccurrences[0].sort;
      return leftStart.localeCompare(rightStart) ||
        left.event_key.localeCompare(right.event_key);
    });
}

function renderMonth(month) {
  activeMonth = month;
  const [year, monthNumber] = month.split('-');
  const monthEntries = entriesForMonth(month);
  monthHeading.textContent = `${monthNames[Number(monthNumber) - 1]} ${year}`;
  tbody.replaceChildren();
  monthEmpty.hidden = monthEntries.length > 0;

  for (const entry of monthEntries) {
  const row = document.createElement('tr');
  const isExcluded = excluded.has(entry.event_key);
  row.classList.toggle('excluded-row', isExcluded);
  const title = document.createElement('td');
  title.className = 'title';
  title.textContent = entry.title;

  const status = document.createElement('small');
  if (isExcluded) {
    status.textContent = entry.suggested_category
      ? 'Excluded from analysis'
      : 'No automatic match · excluded unless assigned';
  } else if (entry.source === 'rule') {
    status.textContent =
      `Auto rule: ${entry.suggested_label} · confirm or change`;
  } else if (entry.source === 'override') {
    status.textContent = `Saved manual category: ${entry.suggested_label}`;
  } else if (entry.suggested_category) {
    status.textContent = 'Previously assigned category';
  } else {
    status.textContent = 'Needs a category';
  }
  title.append(status);

  const dates = document.createElement('td');
  dates.className = 'dates';
  for (const occurrence of entry.monthOccurrences) {
    const stamp = document.createElement('div');
    stamp.textContent = occurrence.label;
    dates.append(stamp);
  }

  const average = document.createElement('td');
  average.textContent = entry.all_day
    ? 'All day / not timed'
    : formatDuration(entry.average_minutes);

  const series = document.createElement('td');
  series.textContent = entry.recurring ? 'Yes' : 'No';

  const excludeCell = document.createElement('td');
  const excludeCheckbox = document.createElement('input');
  excludeCheckbox.type = 'checkbox';
  excludeCheckbox.className = 'exclude-control';
  excludeCheckbox.checked = isExcluded;
  excludeCheckbox.setAttribute('aria-label', `Exclude ${entry.title} from analysis`);
  excludeCheckbox.addEventListener('change', () => {
    if (excludeCheckbox.checked) excluded.add(entry.event_key);
    else excluded.delete(entry.event_key);
    select.disabled = excludeCheckbox.checked;
    row.classList.toggle('excluded-row', excludeCheckbox.checked);
    if (excludeCheckbox.checked) {
      status.textContent = entry.suggested_category
        ? 'Excluded from analysis'
        : 'No automatic match · excluded unless assigned';
    } else if (entry.source === 'rule') {
      status.textContent = `Auto rule: ${entry.suggested_label} · confirm or change`;
    } else if (entry.source === 'override') {
      status.textContent = `Saved manual category: ${entry.suggested_label}`;
    } else {
      status.textContent = 'Category selected';
    } else if (entry.suggested_category) {
      status.textContent = 'Previously assigned category';
    } else {
      status.textContent = 'Needs a category';
    }
    renderMonthCards(activeYear);
    updateProgress();
  });
  excludeCell.append(excludeCheckbox);

  const categoryCell = document.createElement('td');
  const select = document.createElement('select');
  select.dataset.eventKey = entry.event_key;
  select.setAttribute('aria-label', `Category for ${entry.title}`);
  select.disabled = isExcluded;
  const blank = document.createElement('option');
  blank.value = '';
  blank.textContent = 'Choose category…';
  select.append(blank);

  for (const category of categories) {
    const option = document.createElement('option');
    option.value = category.value;
    option.textContent = category.label;
    option.selected = assignments.get(entry.event_key) === category.value;
    select.append(option);
  }
  select.value = assignments.get(entry.event_key) || '';
  select.addEventListener('change', () => {
    assignments.set(entry.event_key, select.value);
    changedCategories.add(entry.event_key);
    if (select.value) {
      excluded.delete(entry.event_key);
      excludeCheckbox.checked = false;
      select.disabled = false;
      if (select.value === (entry.suggested_category || '')) {
        changedCategories.delete(entry.event_key);
      } else {
        changedCategories.add(entry.event_key);
      }
    } else {
      excluded.add(entry.event_key);
      excludeCheckbox.checked = true;
      select.disabled = true;
      changedCategories.add(entry.event_key);
    }
    row.classList.toggle('excluded-row', excludeCheckbox.checked);
    if (!select.value) {
      status.textContent = 'No automatic match · excluded from analysis';
    } else if (select.value !== entry.suggested_category) {
      const label = categories.find((item) => item.value === select.value)?.label;
      status.textContent = `Manual selection: ${label}`;
    } else if (entry.source === 'rule') {
      status.textContent = `Auto rule: ${entry.suggested_label} · confirmed`;
    } else if (entry.source === 'override') {
      status.textContent = `Saved manual category: ${entry.suggested_label}`;
    }
    renderMonthCards(activeYear);
    updateProgress();
  });

  categoryCell.append(select);
  row.append(title, dates, average, series, excludeCell, categoryCell);
  tbody.append(row);
  }
}

function renderMonthCards(year) {
  activeYear = year;
  monthGrid.replaceChildren();
  for (let monthNumber = 1; monthNumber <= 12; monthNumber += 1) {
    const month = `${year}-${String(monthNumber).padStart(2, '0')}`;
    const monthEntries = entriesForMonth(month);
    const reviewed = monthEntries.filter(
      (entry) =>
        assignments.get(entry.event_key) ||
        excluded.has(entry.event_key)
    ).length;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'month-card';
    button.setAttribute('aria-pressed', String(month === activeMonth));
    const name = document.createElement('strong');
    name.textContent = monthNames[monthNumber - 1];
    const count = document.createElement('span');
    count.textContent = monthEntries.length
      ? `${reviewed} of ${monthEntries.length} event types processed`
      : 'No event types';
    button.append(name, count);
    button.addEventListener('click', () => {
      renderMonth(month);
      renderMonthCards(year);
    });
    monthGrid.append(button);
  }
}

function updateProgress() {
  const processed = entries.filter(
    (entry) =>
      assignments.get(entry.event_key) ||
      excluded.has(entry.event_key)
  ).length;
  document.querySelector('#progress').textContent =
    `${processed} of ${entries.length} event types processed or excluded`;
}

for (const year of years) {
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = year;
  button.setAttribute('aria-pressed', String(year === activeYear));
  button.addEventListener('click', () => {
    activeYear = year;
    activeMonth = '';
    renderMonthCards(year);
    const firstMonth = months.find((month) => month.startsWith(year));
    if (firstMonth) renderMonth(firstMonth);
    for (const yearButton of yearPicker.querySelectorAll('button')) {
      yearButton.setAttribute(
        'aria-pressed', String(yearButton.textContent === year)
      );
    }
  });
  yearPicker.append(button);
}

if (!years.includes(activeYear)) {
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = activeYear;
  button.setAttribute('aria-pressed', 'true');
  yearPicker.append(button);
  months.push(...Array.from({length: 12}, (_, index) =>
    `${activeYear}-${String(index + 1).padStart(2, '0')}`
  ));
}
renderMonthCards(activeYear);
const initialMonth = months.find((month) => month.startsWith(activeYear));
if (initialMonth) renderMonth(initialMonth);
updateProgress();

document.querySelector('#proceed').addEventListener('click', async () => {
  const button = document.querySelector('#proceed');
  const unprocessed = entries.filter((entry) =>
    !assignments.get(entry.event_key) && !excluded.has(entry.event_key)
  );
  if (unprocessed.length) {
    document.querySelector('#progress').textContent =
      'Choose a category or exclude each remaining event before proceeding.';
    return;
  }
  button.disabled = true;
  button.textContent = 'Preparing summary…';
  document.querySelector('#progress').textContent =
    'Sending reviewed choices to the local analysis process…';
  try {
    const response = await fetch('/complete', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        categories: Object.fromEntries(assignments),
        excluded: [...excluded],
        changed: [...changedCategories],
      })
    });
    if (!response.ok) throw new Error(await response.text());
    document.querySelector('#progress').textContent =
      'Review saved. The summary is being generated; you can close this page.';
    button.textContent = 'Summary started';
  } catch (error) {
    button.disabled = false;
    button.textContent = 'Proceed to summary analysis';
    document.querySelector('#progress').textContent =
      `Could not continue: ${error.message}`;
  }
});
"""


class _ReviewHTTPServer(HTTPServer):
    """Loopback-only server that receives triage decisions once."""

    def __init__(
        self,
        page_html: str,
        event_keys: set[str],
        categories: set[str],
    ) -> None:
        self.page_html = page_html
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
        if not isinstance(payload, dict):
            raise ValueError("The review submission must be an object.")
        categories = payload.get("categories")
        excluded = payload.get("excluded")
        changed = payload.get("changed")
        if not isinstance(categories, dict):
            raise ValueError("The submission is missing category choices.")
        if not isinstance(excluded, list) or not isinstance(changed, list):
            raise ValueError("The submission is missing review decisions.")
        if set(categories) != server.event_keys:
            raise ValueError(
                "The submitted event keys do not match this review."
            )
        if not set(excluded).issubset(server.event_keys):
            raise ValueError(
                "The submission contains an unknown excluded event."
            )
        if not set(changed).issubset(server.event_keys):
            raise ValueError(
                "The submission contains an unknown changed event."
            )
        for event_key, category in categories.items():
            if not isinstance(category, str):
                raise ValueError("Each category choice must be text.")
            if category and category not in server.categories:
                raise ValueError(f"Unknown category: {category}")
            if not category and event_key not in excluded:
                raise ValueError(
                    "Choose a category or exclude each unclassified event."
                )
        return {
            "categories": categories,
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
        "excluded": representative.override_key
        in options.overrides.excluded_keys,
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
    return {"entries": entries, "months": month_keys}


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
    script = _TRIAGE_SCRIPT.replace("__CATEGORIES__", category_options)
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
        "suggestions. Confirm or change them here; unclassified events are "
        "excluded by default. Your reviewed choices are saved before the "
        "summary is generated.</p>",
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
        f"<script>{script}</script>",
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


def _merge_review_decisions(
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
    reviewed_overrides = _merge_review_decisions(
        overrides, event_keys, submission
    )
    save_overrides(overrides_path, reviewed_overrides, title_by_key)
    return reviewed_overrides, review_url
