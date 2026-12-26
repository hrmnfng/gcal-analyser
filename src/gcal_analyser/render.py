"""Static offline HTML rendering for the summary contract."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any


def render_html(summary: dict[str, Any]) -> str:
    categories = summary.get("categories", [])
    max_count = max((int(row.get("count", 0)) for row in categories), default=0) or 1
    rows = "\n".join(
        "<li class=\"category\" data-count=\""
        + str(int(row.get("count", 0)))
        + "\" data-hours=\""
        + f"{float(row['hours']):.2f}"
        + "\"><div class=\"category-label\"><span>"
        + html.escape(str(row["name"]))
        + "</span><strong class=\"category-value\">"
        + f"{int(row.get('count', 0)):,} events"
        + "</strong></div><div class=\"track\"><span style=\"width:"
        + f"{min(100, int(row.get('count', 0)) / max_count * 100):.1f}%"
        + "\"></span></div></li>"
        for row in categories
    )
    receipts = "".join(
        "<li><span>"
        + html.escape(str(item["label"]))
        + "</span><strong>"
        + str(int(item["count"]))
        + " events</strong></li>"
        for item in summary.get("top_recurring", [])
    ) or "<li>No recurring patterns to show.</li>"
    notes = "".join("<li>" + html.escape(str(note)) + "</li>" for note in summary.get("notes", []))
    data_json = html.escape(json.dumps(summary, ensure_ascii=False), quote=True)
    date_from = summary.get("date_from") or "start"
    date_to = summary.get("date_to") or "present"
    period = (
        f" · {html.escape(str(date_from))} to {html.escape(str(date_to))}"
        if summary.get("date_from") or summary.get("date_to")
        else ""
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="wrapped-summary" content="{data_json}">
<title>Your calendar, in review</title>
<style>
:root{{--ink:#f8f7ff;--muted:#c8c5df;--panel:#211d39;--pink:#ff79bd;--lime:#d9ff72;--blue:#91ddff}}
*{{box-sizing:border-box}}body{{margin:0;color:var(--ink);font:16px/1.5 system-ui,sans-serif;background:radial-gradient(ellipse at 80% 10%,#4f2e7c 0,transparent 38%),linear-gradient(145deg,#11101e,#252047 70%,#17142b);min-height:100vh}}
main{{max-width:1050px;margin:auto;padding:clamp(24px,6vw,72px)}}.eyebrow{{color:var(--lime);font-weight:800;letter-spacing:.16em;text-transform:uppercase;font-size:.75rem}}h1{{font-size:clamp(3rem,9vw,7.5rem);line-height:.9;letter-spacing:-.075em;max-width:850px;margin:24px 0}}.lede{{color:var(--muted);font-size:1.15rem;max-width:600px}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:16px;margin:44px 0}}.card{{background:color-mix(in srgb,var(--panel) 88%,transparent);border:1px solid #ffffff20;border-radius:24px;padding:24px;box-shadow:0 20px 60px #09081755}}.metric{{font-size:clamp(2.5rem,7vw,4.6rem);line-height:1;font-weight:850;letter-spacing:-.06em;color:var(--lime)}}.metric-label{{color:var(--muted);margin-top:12px}}h2{{letter-spacing:-.04em;font-size:1.75rem;margin:0 0 20px}}.category-list,.receipt-list,.notes{{padding:0;list-style:none}}.category{{margin:16px 0}}.category-label,.receipt-list li{{display:flex;justify-content:space-between;gap:12px}}.track{{height:9px;border-radius:99px;background:#ffffff18;margin-top:8px;overflow:hidden}}.track span{{display:block;height:100%;border-radius:99px;background:linear-gradient(90deg,var(--pink),var(--blue))}}.receipt-list li{{padding:12px 0;border-bottom:1px solid #ffffff1b}}.warning{{color:#ffe5a8}}.notes{{color:var(--muted);font-size:.9rem}}footer{{padding-top:24px;color:var(--muted);font-size:.85rem}}.view-toggle{{display:inline-flex;gap:4px;padding:4px;background:#ffffff12;border:1px solid #ffffff20;border-radius:999px;margin-bottom:12px}}.view-toggle button{{border:0;border-radius:999px;padding:8px 14px;background:transparent;color:var(--muted);font:inherit;font-size:.9rem;cursor:pointer}}.view-toggle button[aria-pressed="true"]{{background:var(--lime);color:#19152a;font-weight:750}}.view-toggle button:focus-visible{{outline:2px solid var(--blue);outline-offset:2px}}@media print{{body{{background:#17142b}}main{{padding:24px}}.view-toggle{{display:none}}}}
</style></head>
<body><main>
<div class="eyebrow">Your year, by the hours</div><h1>Calendar<br>in color.</h1>
<p class="lede">A private look back for <strong>{html.escape(str(summary.get('friend', 'you')))}</strong>{period}. Generated locally; no event titles or guest details are included.</p>
<section class="grid" aria-label="Calendar highlights">
<div class="card"><div class="metric">{int(summary.get('event_count', 0)):,}</div><div class="metric-label">events in the mix</div></div>
<div class="card"><div class="metric">{float(summary.get('timed_event_hours', 0)):,.0f}</div><div class="metric-label">event-hours (overlaps count)</div></div>
<div class="card"><div class="metric">{int(summary.get('all_day_event_count', 0)):,}</div><div class="metric-label">all-day events</div></div>
<div class="card"><div class="metric">{int(summary.get('overlap_pair_count', 0)):,}</div><div class="metric-label">overlapping event pairs</div></div>
</section>
<section class="grid"><article class="card"><h2>Where your calendar went</h2><div class="view-toggle" role="group" aria-label="Category chart measure"><button type="button" data-view="count" aria-pressed="true">Event count</button><button type="button" data-view="hours" aria-pressed="false">Hours</button></div><ul class="category-list">{rows}</ul><p class="warning">Uncategorized: {int(summary.get('uncategorized_event_count', 0))} events · {float(summary.get('uncategorized_event_hours', 0)):.1f} h</p></article>
<article class="card"><h2>Your repeat appearances</h2><ul class="receipt-list">{receipts}</ul><p class="metric-label">Titles are intentionally hidden in this export.</p></article></section>
<section class="card"><h2>How to read this</h2><ul class="notes">{notes}</ul><p class="metric-label">Timezone: {html.escape(str(summary.get('timezone', 'UTC')))} · Fragmented days: {int(summary.get('fragmented_day_count', 0))}</p></section>
<footer>Made for your eyes only · Local-first calendar analysis</footer></main>
<script>
document.querySelectorAll('.view-toggle button').forEach((button) => {{
    button.addEventListener('click', () => {{
        const view = button.dataset.view;
        const categories = [...document.querySelectorAll('.category')];
        const max = Math.max(1, ...categories.map((row) => Number(row.dataset[view])));
        document.querySelectorAll('.view-toggle button').forEach((item) => {{
            item.setAttribute('aria-pressed', String(item === button));
        }});
        categories.forEach((row) => {{
            const value = Number(row.dataset[view]);
            row.querySelector('.category-value').textContent = view === 'hours'
                ? `${{value.toFixed(2)}} h`
                : `${{value.toLocaleString()}} events`;
            row.querySelector('.track span').style.width = `${{Math.min(100, value / max * 100)}}%`;
        }});
    }});
}});
</script></body></html>"""


def write_summary(summary: dict[str, Any], output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = output_dir / "summary.json"
    html_path = output_dir / "wrapped.html"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    html_path.write_text(render_html(summary), encoding="utf-8")
    return summary_path, html_path


def render_png(html_path: Path, output_path: Path) -> Path:
    """Capture the static report as a PNG using the optional Playwright extra."""
    if not html_path.is_file():
        raise FileNotFoundError(f"HTML report not found: {html_path}")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("PNG rendering is optional; install with `uv sync --extra png`.") from exc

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
            "Could not launch Chromium for PNG rendering. Install the browser with `uv run playwright install chromium`."
        ) from exc
    return output_path
