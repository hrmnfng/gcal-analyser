"""Render private analytics summaries as static local reports."""

from __future__ import annotations

import csv
import html
import json
from pathlib import Path
from typing import Any

from gcal_analyser.theme import SHARED_THEME_CSS

_STYLES = (
    SHARED_THEME_CSS
    + """
* { box-sizing: border-box; }
body {
  margin: 0;
  min-height: 100vh;
  color: var(--ink);
  font: 16px/1.5 system-ui, sans-serif;
  background:
    radial-gradient(circle at 82% 6%, var(--canvas-glow) 0, transparent 32%),
    linear-gradient(145deg,
      var(--canvas-start), var(--canvas-middle) 58%, var(--canvas-end));
}
main { max-width: 1050px; margin: auto; padding: clamp(24px, 6vw, 72px); }
.eyebrow {
  color: var(--violet);
  font-size: .75rem;
  font-weight: 800;
  letter-spacing: .16em;
  text-transform: uppercase;
}
h1 {
  max-width: 850px;
  margin: 24px 0;
  font-size: clamp(3rem, 9vw, 7.5rem);
  line-height: .9;
  letter-spacing: -.075em;
}
.lede { max-width: 600px; color: var(--muted); font-size: 1.15rem; }
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 16px;
  margin: 44px 0;
}
.card {
  padding: 24px;
  border: 1px solid var(--purple-border);
  border-radius: 24px;
  background: white;
  box-shadow: 0 18px 45px var(--purple-shadow);
}
.metric-card-events {
  border-color: var(--purple-border);
  background: var(--purple-surface);
}
.metric-card-time {
  border-color: var(--teal-border);
  background: var(--teal-surface);
}
.metric-card-allday {
  border-color: var(--gold-border);
  background: var(--gold-surface);
}
.metric-card-overlaps {
  border-color: var(--rose-border);
  background: var(--rose-surface);
}
.metric-card-excluded {
  border-color: var(--blue-border);
  background: var(--blue-surface);
}
.chart-card {
  border-color: var(--purple-border);
  background: var(--paper-surface);
}
.notes-card {
  border-color: var(--blue-border);
  background: var(--blue-surface);
}
.metric {
  color: var(--purple-ink);
  font-size: clamp(2.5rem, 7vw, 4.6rem);
  font-weight: 850;
  line-height: 1;
  letter-spacing: -.06em;
}
.metric-card-time .metric { color: var(--teal-ink); }
.metric-card-allday .metric { color: var(--gold-ink); }
.metric-card-overlaps .metric { color: var(--rose-ink); }
.metric-card-excluded .metric { color: var(--blue-ink); }
.duration-metric {
  font-size: clamp(1.5rem, 4vw, 2.7rem);
  line-height: 1.1;
  letter-spacing: -.04em;
}
.metric-label { margin-top: 12px; color: var(--muted); }
.insight-card { min-width: 0; background: var(--paper-surface); }
.insight-value { overflow-wrap: anywhere; color: var(--indigo);
  font-size: clamp(1.25rem, 3vw, 2rem); font-weight: 800;
  letter-spacing: -.035em; line-height: 1.15; }
h2 { margin: 0 0 20px; font-size: 1.75rem; letter-spacing: -.04em; }
.category-list, .notes { padding: 0; list-style: none; }
.category { margin: 16px 0; }
.category-label {
  display: flex;
  justify-content: space-between;
  gap: 12px;
}
.track {
  height: 10px;
  margin-top: 8px;
  overflow: hidden;
  border-radius: 99px;
  background: color-mix(in srgb, var(--violet) 16%, white);
}
.track span {
  display: block;
  height: 100%;
  border-radius: 99px;
  background: linear-gradient(90deg, var(--violet), var(--indigo));
}
.event-details { margin-top: 10px; color: var(--muted); }
.event-details summary { cursor: pointer; }
.event-list { margin: 8px 0; padding-left: 20px; }
.event-list li { margin: 8px 0; }
.event-title { color: var(--ink); }
.warning { color: var(--lavender); }
.notes { color: var(--muted); font-size: .9rem; }
footer { padding-top: 24px; color: var(--muted); font-size: .85rem; }
.view-toggle {
  display: inline-flex;
  gap: 4px;
  margin-bottom: 12px;
  padding: 4px;
  border: 1px solid color-mix(in srgb, var(--mist) 70%, white);
  border-radius: 999px;
  background: color-mix(in srgb, var(--mist) 22%, white);
}
.view-toggle button {
  padding: 8px 14px;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--muted);
  font: inherit;
  font-size: .9rem;
  cursor: pointer;
}
.view-toggle button[aria-pressed="true"] {
  background: var(--violet);
  color: white;
  font-weight: 750;
}
.view-toggle button:focus-visible { outline: 2px solid var(--violet); }
@media print {
  body { background: var(--canvas-middle); }
  main { padding: 24px; }
  .view-toggle { display: none; }
}
"""
)

_CATEGORY_TOGGLE_SCRIPT = """
document.querySelectorAll('.view-toggle button').forEach((button) => {
  button.addEventListener('click', () => {
    const view = button.dataset.view;
    const dataKey = view === 'minutes' ? 'minutes' : 'count';
    const categories = [...document.querySelectorAll('.category')];
    const max = Math.max(
      1,
      ...categories.map((row) => Number(row.dataset[dataKey]))
    );
    document.querySelectorAll('.view-toggle button').forEach((item) => {
      item.setAttribute('aria-pressed', String(item === button));
    });
    categories.forEach((row) => {
      const value = Number(row.dataset[dataKey]);
      const hours = Math.floor(value / 60);
      const minutes = value % 60;
      const duration = [
        hours ? `${hours} hour${hours === 1 ? '' : 's'}` : '',
        minutes || !hours
          ? `${minutes} minute${minutes === 1 ? '' : 's'}`
          : '',
      ].filter(Boolean).join(' ');
      row.querySelector('.category-value').textContent =
        view === 'minutes'
          ? duration
          : `${value.toLocaleString()} event${value === 1 ? '' : 's'}`;
      row.querySelector('.track span').style.width =
        `${Math.min(100, value / max * 100)}%`;
    });
  });
});
"""


def format_duration(minutes: int | float) -> str:
    """Format a duration rounded to a whole minute, never as decimal hours."""
    total = max(0, int(round(minutes)))
    hours, remainder = divmod(total, 60)
    parts = []
    if hours:
        parts.append(f"{hours} hour" + ("s" if hours != 1 else ""))
    if remainder or not parts:
        parts.append(f"{remainder} minute" + ("s" if remainder != 1 else ""))
    return " ".join(parts)


def _insight_card(label: str, value: Any, detail: str = "") -> str:
    """Render one compact activity or attendee insight card."""
    detail_html = f" · {html.escape(detail)}" if detail else ""
    return (
        '<div class="card insight-card">'
        f'<div class="insight-value">{html.escape(str(value))}</div>'
        f'<div class="metric-label">{html.escape(label)}{detail_html}'
        "</div></div>"
    )


def render_html(summary: dict[str, Any]) -> str:
    """Render the local summary with event details in each category."""
    # Keep markup and metadata together for a stable report export.
    # pylint: disable=too-many-locals
    categories = summary.get("categories", [])
    max_count = (
        max((int(row.get("count", 0)) for row in categories), default=0) or 1
    )
    category_rows = []
    for row in categories:
        count = int(row.get("count", 0))
        event_label = "event" if count == 1 else "events"
        width = min(100, count / max_count * 100)
        event_rows = []
        for event in row.get("events", []):
            duration = (
                "All day"
                if event.get("all_day")
                else format_duration(event.get("duration_minutes") or 0)
            )
            recurrence = " · recurring" if event.get("recurring") else ""
            guests = event.get("attendees", [])
            guest_details = ""
            if guests:
                guest_names = ", ".join(
                    html.escape(str(guest)) for guest in guests
                )
                guest_details = f"<br><span>Guests: {guest_names}</span>"
            event_rows.append(
                '<li><span class="event-title">'
                f"{html.escape(str(event.get('title', '(untitled)')))}</span>"
                f"<br><span>{html.escape(str(event.get('when', '')))}"
                f" · {html.escape(duration)}{recurrence}</span>"
                f"{guest_details}</li>"
            )
        event_details = (
            '<details class="event-details"><summary>'
            f"Show {len(event_rows)} {event_label}</summary>"
            f"<ul class=\"event-list\">{''.join(event_rows)}</ul></details>"
        )
        category_rows.append(
            f'<li class="category" data-count="{count}" '
            f'data-minutes="{int(row.get("minutes", 0))}">'
            '<div class="category-label">'
            f'<span>{html.escape(str(row["name"]))}</span>'
            f'<strong class="category-value">{count:,} {event_label}</strong>'
            '</div><div class="track">'
            f'<span style="width:{width:.1f}%"></span>'
            f"</div>{event_details}</li>"
        )
    category_html = "\n".join(category_rows)
    notes_html = "".join(
        f"<li>{html.escape(str(note))}</li>"
        for note in summary.get("notes", [])
    )
    data_json = html.escape(json.dumps(summary, ensure_ascii=False), quote=True)
    friend = html.escape(str(summary.get("friend", "you")))
    timezone_name = html.escape(str(summary.get("timezone", "UTC")))
    date_from = summary.get("date_from")
    date_to = summary.get("date_to")
    uncategorized_count = int(summary.get("uncategorized_event_count", 0))
    uncategorized_label = "event" if uncategorized_count == 1 else "events"
    activity = summary.get("activity_patterns", {})
    attendee_patterns = summary.get("attendee_patterns", {})
    insight_rows = []
    activity_items = (
        (
            "Most active weekday",
            activity.get("most_common_weekday"),
            "event_count",
        ),
        ("Most active hour", activity.get("most_common_hour"), "event_count"),
        (
            "Most active window",
            activity.get("most_common_window"),
            "event_count",
        ),
    )
    for label, item, count_key in activity_items:
        value = (
            item.get("label") if isinstance(item, dict) else "No timed events"
        )
        detail = (
            f"{item[count_key]} timed events" if isinstance(item, dict) else ""
        )
        insight_rows.append(_insight_card(label, value, detail))

    frequent = attendee_patterns.get("most_frequent")
    most_time = attendee_patterns.get("most_time")
    frequent_value = (
        frequent.get("email")
        if isinstance(frequent, dict)
        else "No guest email data"
    )
    frequent_detail = (
        f"{frequent['event_count']} shared events"
        if isinstance(frequent, dict)
        else ""
    )
    time_value = (
        most_time.get("email")
        if isinstance(most_time, dict)
        else "No guest email data"
    )
    time_detail = (
        format_duration(most_time.get("minutes", 0))
        if isinstance(most_time, dict)
        else ""
    )
    for label, value, detail in (
        ("Most frequent attendee email", frequent_value, frequent_detail),
        ("Most time with attendee email", time_value, time_detail),
    ):
        insight_rows.append(_insight_card(label, value, detail))
    insight_html = "".join(insight_rows)
    period = ""
    if date_from or date_to:
        period = (
            f" from {html.escape(str(date_from or 'start'))}"
            f" to {html.escape(str(date_to or 'present'))}"
        )

    html_parts = [
        "<!doctype html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f'<meta name="wrapped-summary" content="{data_json}">',
        "<title>Your calendar, in review</title>",
        f"<style>{_STYLES}</style>",
        "</head>",
        "<body><main>",
        '<div class="eyebrow">Your year, by the hours</div>',
        "<h1>Calendar<br>in color.</h1>",
        '<p class="lede">A private look back for '
        f"{friend}{period}.<br>"
        "Generated locally; event details are included for this "
        "local report.</p>",
        '<section class="grid" aria-label="Calendar highlights">',
        '<div class="card metric-card-events"><div class="metric">'
        f"{int(summary.get('event_count', 0)):,}</div>"
        '<div class="metric-label">events in the mix</div></div>',
        '<div class="card metric-card-time">'
        '<div class="metric duration-metric">'
        f"{format_duration(summary.get('timed_event_minutes', 0))}</div>"
        '<div class="metric-label">event time (overlaps count)</div></div>',
        '<div class="card metric-card-allday"><div class="metric">'
        f"{int(summary.get('all_day_event_count', 0)):,}</div>"
        '<div class="metric-label">all-day events</div></div>',
        '<div class="card metric-card-overlaps"><div class="metric">'
        f"{int(summary.get('overlap_pair_count', 0)):,}</div>"
        '<div class="metric-label">overlapping event pairs</div></div>',
        '<div class="card metric-card-excluded"><div class="metric">'
        f"{int(summary.get('excluded_event_count', 0)):,}</div>"
        '<div class="metric-label">events excluded in triage</div></div>',
        "</section>",
        '<section class="grid" aria-label="Activity patterns">',
        insight_html,
        "</section>",
        '<section class="grid">',
        '<article class="card chart-card"><h2>Where your calendar went</h2>',
        '<div class="view-toggle" role="group" '
        'aria-label="Category chart measure">',
        '<button type="button" data-view="count" '
        'aria-pressed="true">Event count</button>',
        '<button type="button" data-view="minutes" '
        'aria-pressed="false">Time used</button></div>',
        f'<ul class="category-list">{category_html}</ul>',
        '<p class="warning">Uncategorized: '
        f"{uncategorized_count} {uncategorized_label} · "
        f"{format_duration(summary.get('uncategorized_event_minutes', 0))}"
        "</p></article>",
        "</section>",
        '<section class="card notes-card"><h2>How to read this</h2>',
        f'<ul class="notes">{notes_html}</ul>',
        '<p class="metric-label">Timezone: '
        f"{timezone_name} · Fragmented days: "
        f"{int(summary.get('fragmented_day_count', 0))}</p></section>",
        "<footer>Made for your eyes only · "
        "Local-first calendar analysis</footer>",
        "</main>",
        f"<script>{_CATEGORY_TOGGLE_SCRIPT}</script>",
        "</body></html>",
    ]
    return "\n".join(html_parts)


def write_summary(
    summary: dict[str, Any], output_dir: Path
) -> tuple[Path, Path, Path]:
    """Write JSON, HTML, and CSV artifacts for one wrapped report."""
    output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = output_dir / "wrapped-summary.json"
    html_path = output_dir / "wrapped.html"
    events_path = output_dir / "wrapped-events.csv"
    summary_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    html_path.write_text(render_html(summary), encoding="utf-8")
    with events_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                "category",
                "title",
                "when",
                "duration_minutes",
                "all_day",
                "recurring",
                "attendees",
            ],
        )
        writer.writeheader()
        for category in summary.get("categories", []):
            for event in category.get("events", []):
                writer.writerow(
                    {
                        "category": category.get("name", ""),
                        "title": event.get("title", ""),
                        "when": event.get("when", ""),
                        "duration_minutes": event.get("duration_minutes", ""),
                        "all_day": str(event.get("all_day", False)).lower(),
                        "recurring": str(event.get("recurring", False)).lower(),
                        "attendees": "; ".join(event.get("attendees", [])),
                    }
                )
    return summary_path, html_path, events_path


def render_png(html_path: Path, output_path: Path) -> Path:
    """Capture a static report as PNG with optional Playwright support."""
    if not html_path.is_file():
        raise FileNotFoundError(f"HTML report not found: {html_path}")
    try:
        # Import lazily because Playwright is an optional dependency.
        # pylint: disable=import-outside-toplevel
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "PNG rendering is optional; install with `uv sync --extra png`."
        ) from exc

    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            page.goto(html_path.resolve().as_uri(), wait_until="load")
            page.screenshot(path=str(output_path), full_page=True)
            browser.close()
    except Exception as exc:
        raise RuntimeError(
            "Could not launch Chromium. "
            "Run `uv run playwright install chromium`."
        ) from exc
    return output_path
