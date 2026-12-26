"""Generate a local page for reviewing calendar event categories."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from gcal_analyser.analytics import _filter_to_date_range
from gcal_analyser.categorize import (
    CategoryOverrides,
    assign_category,
    display_category,
    normalize_title,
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
const assignments = new Map(
  entries.map((entry) => [entry.event_key, entry.suggested_category || ''])
);
const excluded = new Set(
  entries.filter((entry) => entry.excluded).map((entry) => entry.event_key)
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
    status.textContent = 'Excluded from analysis';
  } else if (entry.source === 'rule') {
    status.textContent = `Suggested: ${entry.suggested_label} (rule)`;
  } else if (entry.source === 'override') {
    status.textContent = 'Current manual override';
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
    status.textContent = excludeCheckbox.checked
      ? 'Excluded from analysis'
      : entry.source === 'rule'
        ? `Suggested: ${entry.suggested_label} (rule)`
        : entry.source === 'override'
          ? 'Current manual override'
          : entry.suggested_category
            ? 'Previously assigned category'
            : 'Needs a category';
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

document.querySelector('#download').addEventListener('click', () => {
  const quote = (value) => `"${String(value).replaceAll('"', '""')}"`;
  const rows = entries
    .filter((entry) =>
      assignments.get(entry.event_key) ||
      excluded.has(entry.event_key)
    )
    .sort((left, right) =>
      left.event_key.localeCompare(right.event_key)
    )
    .map((entry) => {
      const eventKey = quote(entry.event_key);
      const title = quote(entry.title);
      const category = quote(assignments.get(entry.event_key) || '');
      const isExcluded = excluded.has(entry.event_key);
      return `${eventKey},${title},${category},${isExcluded}`;
    });
  const csv = ['event_key,title,category,exclude', ...rows].join('\\r\\n');
  const blob = new Blob([csv], {type: 'text/csv;charset=utf-8'});
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = 'categories.csv';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  document.querySelector('#progress').textContent =
    `${rows.length} category/exclusion decisions downloaded. ` +
    'Use this file with --overrides.';
});
"""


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
        "<p>Review each unique event title and confirm or change its "
        "suggested category. Download a CSV to use as overrides on the "
        "next run.</p>",
        "<p>Every event type is shown, including ones already assigned by "
        "rules or overrides. Choose a month to review its events "
        "in date order.</p>",
        '<div class="notice"><strong>Private page:</strong> this review '
        "includes raw calendar titles and timestamps. Keep it local and do not "
        "share or publish this file.</div>",
        '<div class="toolbar">',
        '<button id="download" type="button">Download categories.csv</button>',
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
