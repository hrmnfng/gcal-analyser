"""Render private analytics summaries as static local reports."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

_STYLES = """
:root {
  --ink: #fff;
  --muted: #A3A3CC;
  --panel: #292966;
  --lavender: #CCCCFF;
  --violet: #5C5C99;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  min-height: 100vh;
  color: var(--ink);
  font: 16px/1.5 system-ui, sans-serif;
  background: radial-gradient(ellipse at 80% 10%, #5C5C99 0, transparent 38%),
    linear-gradient(145deg, #292966, #20204f 70%, #11111f);
}
main { max-width: 1050px; margin: auto; padding: clamp(24px, 6vw, 72px); }
.eyebrow {
  color: var(--lavender);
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
  border: 1px solid var(--violet);
  border-radius: 24px;
  background: #292966e8;
  box-shadow: 0 20px 60px #11111f66;
}
.metric {
  color: var(--lavender);
  font-size: clamp(2.5rem, 7vw, 4.6rem);
  font-weight: 850;
  line-height: 1;
  letter-spacing: -.06em;
}
.duration-metric {
  font-size: clamp(1.5rem, 4vw, 2.7rem);
  line-height: 1.1;
  letter-spacing: -.04em;
}
.metric-label { margin-top: 12px; color: var(--muted); }
h2 { margin: 0 0 20px; font-size: 1.75rem; letter-spacing: -.04em; }
.category-list, .notes { padding: 0; list-style: none; }
.category { margin: 16px 0; }
.category-label {
  display: flex;
  justify-content: space-between;
  gap: 12px;
}
.track {
  height: 9px;
  margin-top: 8px;
  overflow: hidden;
  border-radius: 99px;
  background: #ffffff18;
}
.track span {
  display: block;
  height: 100%;
  border-radius: 99px;
  background: linear-gradient(90deg, #A3A3CC, #CCCCFF);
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
  border: 1px solid #A3A3CC66;
  border-radius: 999px;
  background: #5C5C9944;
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
  background: var(--lavender);
  color: var(--panel);
  font-weight: 750;
}
.view-toggle button:focus-visible { outline: 2px solid #A3A3CC; }
@media print {
  body { background: #17142b; }
  main { padding: 24px; }
  .view-toggle { display: none; }
}
"""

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
        f"<strong>{friend}</strong>{period}.<br>"
        "Generated locally; event details are included for this local report.</p>",
        '<section class="grid" aria-label="Calendar highlights">',
        '<div class="card"><div class="metric">'
        f"{int(summary.get('event_count', 0)):,}</div>"
        '<div class="metric-label">events in the mix</div></div>',
        '<div class="card"><div class="metric duration-metric">'
        f"{format_duration(summary.get('timed_event_minutes', 0))}</div>"
        '<div class="metric-label">event time (overlaps count)</div></div>',
        '<div class="card"><div class="metric">'
        f"{int(summary.get('all_day_event_count', 0)):,}</div>"
        '<div class="metric-label">all-day events</div></div>',
        '<div class="card"><div class="metric">'
        f"{int(summary.get('overlap_pair_count', 0)):,}</div>"
        '<div class="metric-label">overlapping event pairs</div></div>',
        '<div class="card"><div class="metric">'
        f"{int(summary.get('excluded_event_count', 0)):,}</div>"
        '<div class="metric-label">events excluded in triage</div></div>',
        "</section>",
        '<section class="grid">',
        '<article class="card"><h2>Where your calendar went</h2>',
        '<div class="view-toggle" role="group" '
        'aria-label="Category chart measure">',
        '<button type="button" data-view="count" '
        'aria-pressed="true">Event count</button>',
        '<button type="button" data-view="minutes" '
        'aria-pressed="false">Time used</button></div>',
        f'<ul class="category-list">{category_html}</ul>',
        '<p class="warning">Uncategorized: '
        f"{int(summary.get('uncategorized_event_count', 0))} events · "
        f"{format_duration(summary.get('uncategorized_event_minutes', 0))}"
        "</p></article>",
        "</section>",
        '<section class="card"><h2>How to read this</h2>',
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
) -> tuple[Path, Path]:
    """Write summary JSON and its static HTML presentation."""
    output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = output_dir / "summary.json"
    html_path = output_dir / "wrapped.html"
    summary_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    html_path.write_text(render_html(summary), encoding="utf-8")
    return summary_path, html_path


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
