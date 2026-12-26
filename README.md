# GCal Analyser

A local-first Python CLI for analysing Google Calendar exports and generating a privacy-safe, static Wrapped-style HTML report. Calendar content and OAuth tokens remain on your machine. No backend or database is used.

## Requirements

- Python 3.11+
- [uv](https://docs.astral.sh/uv/)

## Install

```sh
uv sync --extra dev
```

Optional integrations:

- Google Calendar API: `uv sync --extra dev --extra google`
- PNG screenshots: `uv sync --extra dev --extra png`, then `uv run playwright install chromium`; run `uv run gcal-analyser render-png` after generating the HTML deck.

## Quick start with an export

Each analysis is a fresh, self-contained run: the command reads a new ICS/JSON file or fetches events from Google, analyses those events in memory, and writes only the requested report files. Use `--input` for a local ICS or Google-shaped JSON file.

```sh
uv run gcal-analyser analyse --input path/to/calendar.ics --year 2026
```

ICS/JSON files are read fresh each run and are not saved as an event cache. Limit analysis to a calendar year or inclusive date range using `--year 2026` or `--date-from 2026-04-01 --date-to 2026-09-30`. Dates are interpreted in the configured timezone; timed events crossing the range edges are included and their counted duration is clipped to the range. You can also set `date_from` and/or `date_to` in `config.toml`.

The importer accepts a local JSON export in the same shape as Google Calendar `events.list` items. Generated files are written to `output/summary.json` and `output/wrapped.html` and omit raw titles, descriptions, locations, attendee data, and exact event times by default. Source events are held in memory only during that run.

## Categories

The default target timezone is Sydney (`Australia/Sydney`). Change `timezone` in `config.toml` or pass `--timezone Europe/London` to use another IANA timezone name, such as `America/Los_Angeles` or `Asia/Tokyo`; Python's standard timezone database parses these identifiers. Edit the rest of `config.toml` to adjust friend profile, shared categories, deterministic keyword rules, and fragmentation threshold. Edit `categories.csv` to add manual event decisions (columns: `event_key,title,category,exclude`). The event key is a Google/ICS event ID for a standalone event or a recurring-series ID for a series; the title is informational. This keeps same-title standalone events' manual choices independent. The `exclude` column is optional. A manual category override takes precedence over a rule; otherwise, title keyword rules are evaluated independently for each event. In triage, unmatched events start excluded until categorized; without triage, unmatched events are omitted from analysis.

The category chart starts in **event count** view and includes a toggle to switch to timed event-hours. Event counts include all-day events; all-day events are counted separately and excluded from timed event-hour totals. Timed multi-day events use elapsed duration. Overlaps are flagged but event-hours are not de-duplicated. The report intentionally uses anonymous event-type labels rather than exporting raw titles.

The HTML report uses a lavender palette (`#CCCCFF`, `#A3A3CC`, `#5C5C99`, `#292966`). Durations are shown as whole hours and minutes, not decimal hours.

### Manual category triage

Until an LLM review is integrated, every analysis generates and opens a local interactive triage page by default. Pass `--no-triage` to skip it:

```sh
uv run gcal-analyser analyse --input path/to/calendar.ics --year 2026
uv run gcal-analyser analyse --input path/to/calendar.ics --year 2026 --no-triage
```

The page opens with a clickable 12-month preview. Choose a month to review events in chronological order; years are selectable when the input spans multiple years. Every standalone calendar event is independently reviewable even when another event has the same title. Recurring instances share a manual decision only when their series ID matches. The title is not used as a manual lookup key; deterministic title rules still run separately on every event.

**Automatic rule vs. triage suggestion:** configured keyword rules assign a provisional category before triage. Triage shows that result as an **Auto rule** suggestion, preselects it, and lets you confirm it or choose a different category. This is not a second categorizer: the dropdown is the human review/override step for the rule result. Existing CSV assignments appear as saved manual categories. Events with no automatic or saved category start excluded; assign one of the six shared categories (`relationships`, `friends`, `family`, `health`, `career`, `self-care`) or **Misc**, or leave them excluded.

Each row shows its date/time stamp(s), average duration, recurrence status, and an exclusion checkbox. Exclusions persist by event/series key and apply only to that identity in later analyses. Excluded events remain visible in triage so they can be re-included; their category dropdown is disabled while excluded. Click **Proceed to summary analysis** to save reviewed category/exclusion changes to the configured overrides CSV and generate the summary. The Wrapped summary reports how many event instances were excluded. With `--no-triage`, unmatched events are excluded automatically. The triage page includes raw event titles and timestamps, unlike the redacted Wrapped deck, so keep it private and do not share it. Future LLM categorization should propose/verify suggestions through the same review workflow; no LLM is currently called.

## Google Calendar API (optional)

1. Create a Google Cloud project, enable the Google Calendar API, configure the OAuth consent screen as **External / Testing**, and add each participant as a test user.
2. Create a Desktop app OAuth client and save its downloaded JSON as `credentials.json` in the project directory. Do not commit it; `.gitignore` excludes common credential and token filenames.
3. Install the optional dependency and run:

```sh
uv sync --extra dev --extra google
uv run gcal-analyser analyse --google --year 2026 --credentials credentials.json
```

The same `analyse` command accepts either `--input FILE` or `--google`. Google input requires a date range (`--year`, `--date-from`/`--date-to`, or `--time-min`/`--time-max`) to avoid unintentionally fetching all history. Year/date bounds are converted to midnight in the configured timezone, including daylight-saving changes. Google access requests the read-only `calendar.events.readonly` scope and fetches expanded recurring instances with pagination. Calendar events are not persisted between runs. The OAuth `token.json` is retained locally so Google does not require interactive authorization every time; it is authentication state, not a calendar-data cache.

## Privacy and limitations

- No LLM provider is configured or called by this MVP. Future taxonomy discovery must remain explicit opt-in and send only collapsed, minimized metadata.
- Generated summary and HTML exports do not include event titles or timestamps. Imported/fetched event objects exist in memory only while a run is executing.
- Delete `token.json` if you want to revoke the locally stored OAuth session; this does not delete OAuth client credentials or generated reports.
- Friend-adaptive LLM discovery is deferred; HTML generation works without browser tooling, while PNG output requires the optional Playwright extra.
