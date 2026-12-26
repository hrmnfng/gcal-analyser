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
    overrides: dict[str, str]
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
"""

_TRIAGE_SCRIPT = """
const entries = JSON.parse(
  document.querySelector('#triage-data').textContent
);
const categories = __CATEGORIES__;
const tbody = document.querySelector('#rows');

function formatDuration(minutes) {
  if (!minutes) return 'All day / not timed';
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  const parts = [];
  if (hours) parts.push(`${hours} hour${hours === 1 ? '' : 's'}`);
  if (rest || !hours) parts.push(`${rest} minute${rest === 1 ? '' : 's'}`);
  return parts.join(' ');
}

for (const entry of entries) {
  const row = document.createElement('tr');
  const title = document.createElement('td');
  title.className = 'title';
  title.textContent = entry.title;

  const status = document.createElement('small');
  if (entry.source === 'rule') {
    status.textContent = `Suggested: ${entry.suggested_label} (rule)`;
  } else if (entry.source === 'override') {
    status.textContent = 'Current manual override';
  } else {
    status.textContent = 'Needs a category';
  }
  title.append(status);

  const dates = document.createElement('td');
  dates.className = 'dates';
  for (const timestamp of entry.datetimes) {
    const stamp = document.createElement('div');
    stamp.textContent = timestamp;
    dates.append(stamp);
  }

  const average = document.createElement('td');
  average.textContent = entry.all_day
    ? 'All day / not timed'
    : formatDuration(entry.average_minutes);

  const series = document.createElement('td');
  series.textContent = entry.recurring ? 'Yes' : 'No';

  const categoryCell = document.createElement('td');
  const select = document.createElement('select');
  select.dataset.title = entry.normalized_title;
  const blank = document.createElement('option');
  blank.value = '';
  blank.textContent = 'Choose category…';
  select.append(blank);

  for (const category of categories) {
    const option = document.createElement('option');
    option.value = category.value;
    option.textContent = category.label;
    option.selected = entry.suggested_category === category.value;
    select.append(option);
  }

  categoryCell.append(select);
  row.append(title, dates, average, series, categoryCell);
  tbody.append(row);
}

document.querySelector('#empty').hidden = entries.length > 0;
document.querySelector('#progress').textContent =
  `${entries.length} unique event titles to review`;

document.querySelector('#download').addEventListener('click', () => {
  const assignments = new Map();
  for (const select of document.querySelectorAll('select[data-title]')) {
    if (select.value) assignments.set(select.dataset.title, select.value);
  }
  const quote = (value) => `"${String(value).replaceAll('"', '""')}"`;
  const rows = [...assignments.entries()]
    .sort(([left], [right]) => left.localeCompare(right))
    .map(([title, category]) => `${quote(title)},${quote(category)}`);
  const csv = ['title,category', ...rows].join('\\r\\n');
  const blob = new Blob([csv], {type: 'text/csv;charset=utf-8'});
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = 'categories.csv';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  document.querySelector('#progress').textContent =
    `${assignments.size} reviewed categories downloaded. ` +
    'Use this file with --overrides.';
});
"""


def _event_datetime(event: CalendarEvent, zone: ZoneInfo) -> str:
    """Format an event's start date/time for the local review page."""
    if event.all_day:
        return event.start.date().strftime("%a %d %b %Y")
    return event.start.astimezone(zone).strftime("%a %d %b %Y, %H:%M")


def _triage_entry(
    title_group: list[CalendarEvent],
    normalized_title: str,
    options: _TriageOptions,
) -> dict[str, Any]:
    representative = title_group[0]
    category, source = assign_category(
        representative.title,
        options.rules,
        options.overrides,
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
        "normalized_title": normalized_title,
        "datetimes": [
            _event_datetime(event, options.zone)
            for event in sorted(title_group, key=lambda item: item.start)
        ],
        "average_minutes": average_minutes,
        "recurring": any(event.recurring_event_id for event in title_group),
        "all_day": all(event.all_day for event in title_group),
        "suggested_category": category,
        "suggested_label": display_category(category) if category else None,
        "source": source,
    }


def _triage_payload(
    events: list[CalendarEvent],
    config: dict[str, Any],
    overrides: dict[str, str],
) -> list[dict[str, Any]]:
    zone = ZoneInfo(config.get("timezone", "Australia/Sydney"))
    date_from = config.get("date_from")
    date_to = config.get("date_to")
    events = _filter_to_date_range(
        events,
        zone,
        date.fromisoformat(date_from) if date_from else None,
        date.fromisoformat(date_to) if date_to else None,
    )
    title_groups: dict[str, list[CalendarEvent]] = defaultdict(list)
    for event in events:
        if event.status != "cancelled" and event.end >= event.start:
            title_groups[normalize_title(event.title)].append(event)

    options = _TriageOptions(
        zone=zone,
        rules=config.get("category_rules", {}),
        overrides=overrides,
        categories=set(config["shared_categories"]) | {"misc"},
    )
    return [
        _triage_entry(group, title, options)
        for title, group in sorted(title_groups.items())
    ]


def render_triage_html(
    events: list[CalendarEvent],
    config: dict[str, Any],
    overrides: dict[str, str] | None = None,
) -> str:
    """Build an interactive local review page containing raw event titles."""
    rows = _triage_payload(events, config, overrides or {})
    safe_data = (
        json.dumps(rows, ensure_ascii=False)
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
        '<div class="notice"><strong>Private page:</strong> this review '
        "includes raw calendar titles and timestamps. Keep it local and do not "
        "share or publish this file.</div>",
        '<div class="toolbar">',
        '<button id="download" type="button">Download categories.csv</button>',
        '<span class="progress" id="progress" aria-live="polite"></span>',
        "</div>",
        '<div class="table-wrap"><table>',
        "<thead><tr><th>Event title</th><th>When</th>",
        "<th>Average duration</th><th>Series</th>"
        "<th>Category</th></tr></thead>",
        '<tbody id="rows"></tbody></table>',
        '<div class="empty" id="empty" hidden>',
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
    overrides: dict[str, str],
    path: Path,
) -> Path:
    """Write the private category review page to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        render_triage_html(events, config, overrides), encoding="utf-8"
    )
    return path
