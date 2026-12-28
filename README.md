# GCal Analyser

A local-first Python CLI for analysing Google Calendar exports and generating a static Wrapped-style HTML report. Calendar content and OAuth tokens remain on your machine. Generated reports include event and guest details, so keep them private. No backend or database is used.

The same Python analysis core can also run as a private Vercel web app. The
hosted path uses Google OAuth and does not persist calendar events or reports.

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

## Portable app for Windows or Intel Mac

The GitHub releases include an ICS-first portable archive for Windows x64 and Intel macOS. Download the archive for your computer, extract it, and keep `gcal-analyser`, `config.toml`, `triaged-categories.csv`, and `README.md` in the same folder. The released `triaged-categories.csv` is an empty schema-only starter. Python and uv are not required.

- On Windows, double-click `gcal-analyser.exe` and choose an `.ics` or `.json` export in the file picker. You can also drag an `.ics` file onto the executable.
- On an Intel Mac, run `./gcal-analyser` from the extracted folder and choose the export. The unsigned build may require **Open** from Finder's context menu the first time.
- For a calendar containing multiple years, the portable app asks which year to analyse before triage. The selected year limits the analysis and the final report; the triage year/month controls only navigate within that already-filtered set.
- The executable opens a local triage page, then generates `output/wrapped-summary.json`, `output/wrapped.html`, and `output/wrapped-events.csv` and opens the private report.
- Triage saves category and exclusion decisions in `triaged-categories.csv` beside the executable. This generated personal-state file is ignored by Git. Existing `categories.csv` files remain readable as a legacy fallback.
- `credentials.json` and `token.json` are not included and are not needed for ICS/JSON analysis. Google Calendar OAuth remains optional, but requires your own desktop-app `credentials.json` and test-user authorization.

## Quick start with an export

Each analysis is a fresh, self-contained run: the command reads a new ICS/JSON file or fetches events from Google, analyses those events in memory, and writes only the requested report files. Use `--input` for a local ICS or Google-shaped JSON file.

```sh
uv run gcal-analyser analyse --input path/to/calendar.ics --year 2026
```

ICS/JSON files are read fresh each run and are not saved as an event cache. Limit analysis to a calendar year or inclusive date range using `--year 2026` or `--date-from 2026-04-01 --date-to 2026-09-30`. Dates are interpreted in the configured timezone; timed events crossing the range edges are included and their counted duration is clipped to the range. You can also set `date_from` and/or `date_to` in `config.toml`.

The importer accepts a local JSON export in the same shape as Google Calendar `events.list` items. Generated report files are written to `output/wrapped-summary.json`, `output/wrapped.html`, and `output/wrapped-events.csv`. They contain event titles, start times and available guest names or email addresses: keep them private. `wrapped-events.csv` contains one row for each event included in the final grouped categories. Source events are held in memory only during that run.

## Categories

The default target timezone is Sydney (`Australia/Sydney`). Change `timezone` in `config.toml` or pass `--timezone Europe/London` to use another IANA timezone name, such as `America/Los_Angeles` or `Asia/Tokyo`; Python's standard timezone database parses these identifiers. Edit the rest of `config.toml` to adjust friend profile, shared categories, deterministic keyword rules, and fragmentation threshold. Edit `triaged-categories.csv` to add manual event decisions (columns: `event_key,title,category,exclude`). Existing `categories.csv` files are still read when no `triaged-categories.csv` exists. The event key is a Google/ICS event ID for a standalone event or a recurring-series ID for a series; the title is informational. This keeps same-title standalone events' manual choices independent. The `exclude` column is optional. A manual category override takes precedence over a rule; otherwise, title keyword rules are evaluated independently for each event. In triage, unmatched events start with no category and the exclusion checkbox unchecked; without triage, unmatched events are omitted from analysis.

The category chart starts in **event count** view and includes a toggle to switch to timed event-hours. Expand each category to see its included events, dates, durations and available guests. Event counts include all-day events; all-day events are counted separately and excluded from timed event-hour totals. Timed multi-day events use elapsed duration. Overlaps are flagged but event-hours are not de-duplicated.

The HTML report uses a lavender palette (`#CCCCFF`, `#A3A3CC`, `#5C5C99`, `#292966`). Durations are shown as whole hours and minutes, not decimal hours.

### Manual category triage

Every analysis opens a local interactive triage page by default. Pass `--no-triage` to skip it:

```sh
uv run gcal-analyser analyse --input path/to/calendar.ics --year 2026
uv run gcal-analyser analyse --input path/to/calendar.ics --year 2026 --no-triage
```

The page opens with a clickable 12-month preview. Choose a month to review events in chronological order; years are selectable when the input spans multiple years. Every standalone calendar event is independently reviewable even when another event has the same title. Recurring instances share a manual decision only when their series ID matches. The title is not used as a manual lookup key; deterministic title rules still run separately on every event.

**Automatic rule vs. triage suggestion:** configured keyword rules assign a provisional category before triage. Triage shows that result as an **Auto rule** suggestion, preselects it, and lets you confirm it or choose a different category. This is not a second categorizer: the dropdown is the human review/override step for the rule result. Existing CSV assignments appear as saved manual categories. Events with no automatic or saved category begin at **Choose category…** with the Exclude checkbox unchecked; choosing a category includes them, while leaving the dropdown blank causes them to be omitted when proceeding. The Exclude checkbox is only for an explicit user exclusion.

Each row shows its date/time stamp(s), average duration, recurrence status, and an exclusion checkbox. All exclusion checkboxes begin unchecked; leaving a category blank omits that event from the summary. Excluded events remain visible in triage so they can be re-included; their category dropdown is disabled while excluded. Click **Proceed to summary analysis** to save decisions to the configured overrides CSV and generate and open the Wrapped report. The Wrapped summary reports both excluded event instances and the count and duration of uncategorized events. With `--no-triage`, unmatched events are excluded automatically but remain represented in the uncategorized totals.

## Google Calendar API (optional)

1. Create a Google Cloud project, enable the Google Calendar API, configure the OAuth consent screen as **External / Testing**, and add each participant as a test user.
2. Create a Desktop app OAuth client and save its downloaded JSON as `credentials.json` in the project directory. Do not commit it; `.gitignore` excludes common credential and token filenames.
3. Install the optional dependency and run:

```sh
uv sync --extra dev --extra google
uv run gcal-analyser analyse --google --year 2026 --credentials credentials.json
```

The same `analyse` command accepts either `--input FILE` or `--google`. Google input requires a date range (`--year`, `--date-from`/`--date-to`, or `--time-min`/`--time-max`) to avoid unintentionally fetching all history. Year/date bounds are converted to midnight in the configured timezone, including daylight-saving changes. Google access requests the read-only `calendar.events.readonly` scope and fetches expanded recurring instances with pagination. Calendar events are not persisted between runs. The OAuth `token.json` is retained locally so Google does not require interactive authorization every time; it is authentication state, not a calendar-data cache.

## Private Vercel deployment

The Vercel entrypoint is `gcal_analyser.web:app`. It exposes only the Google
Calendar OAuth flow and uses the existing request-scoped analysis, triage, and
report rendering code. After sign-in, the hosted setup page lists the user's
accessible calendars. Users select which calendars to include, then choose the
year, timezone, categories, and category keyword rules for that run. Only
checked calendars and the selected year are requested from Google. The hosted
profile label remains "you". Setup values are validated server-side and are not
persisted.

1. Rotate any previously exposed OAuth secret. Do not reuse the desktop OAuth
   client for deployment.
2. In the existing Google Cloud project, keep the OAuth consent screen in
   **Testing** and add each permitted person as a test user.
3. Create an OAuth client with application type **Web application**.
4. Deploy the repository to Vercel. The first assigned
   `<project>.vercel.app` hostname can be used; a custom domain is optional.
5. Set these Vercel environment variables for Production:
   - `GOOGLE_CLIENT_ID`
   - `GOOGLE_CLIENT_SECRET`
   - `SESSION_SECRET`: at least 32 random characters
   - `APP_BASE_URL`: the exact production HTTPS URL
   - `ALLOWED_EMAILS`: comma-separated permitted Google account emails
6. Add `<APP_BASE_URL>/auth/callback` as an authorized redirect URI in the
   Google web OAuth client.
7. Redeploy after changing environment variables.

The hosted route requests `calendar.events.readonly`,
`calendar.calendarlist.readonly`, `openid`, and the user's canonical
`userinfo.email` scope. OAuth uses PKCE, and the authorization state
and code verifier are kept in a short-lived encrypted HttpOnly cookie. The
email allow-list is checked during sign-in and on every use of the encrypted
session cookie. OAuth tokens are also encrypted in an HttpOnly cookie;
calendar events and generated reports exist only for the active request.
Manual triage decisions are not persisted between sessions. The request-only
hosted design fetches the selected calendar again when generating the final
report, so it does not provide durable cross-request progress or background
jobs. Browser loading feedback remains visible while Vercel performs the fetch.
Google Calendar transport calls have bounded timeouts; failures return a safe
retry message and are logged without event titles or token contents.

The report and triage responses contain private event titles, timestamps, and
guest details. They use `no-store`, strict referrer, frame-denial, and
content-security headers. Vercel preview URLs are public infrastructure, so
use the same email allow-list and a separate Google callback registration
before exposing preview deployments.

When testing a Preview deployment, use Vercel's stable Git branch URL rather
than its unique per-commit URL. Configure `APP_BASE_URL` separately for the
Preview and Production environments. Each value must exactly match its
environment's origin and registered Google callback:

```text
<origin>/auth/callback
```

Do not initiate sign-in from Preview when `APP_BASE_URL` points to Production:
the application redirects sign-in to the configured origin so its encrypted
state cookie and callback remain on the same deployment environment.

### Hosted browser gotchas

- A sign-in CSP error involving `form-action` is a browser-engine/security-policy
  issue, not an Intel Mac, Apple Silicon, Windows, or mobile OS issue. Chrome and
  Edge use Chromium and may block the Google OAuth form redirect when the server
  policy remains too strict. Firefox can complete the same flow without showing
  the same failure.
- The hosted CSP permits forms to target the current origin and exactly
  `https://accounts.google.com`; it must not be broadened to arbitrary external
  form targets.
- When investigating differences between browsers, first confirm the deployed
  environment and response headers. Cached pages or an existing session can
  bypass a new OAuth attempt and make one browser appear unaffected.

## Generated files

- **Input/state:** `config.toml` is the editable configuration; `triaged-categories.csv` stores manual categories and exclusions. A local Google OAuth run may additionally create `token.json` beside the executable or project files when credentials are supplied.
- **Report stage:** each analysis writes `output/wrapped-summary.json`, `output/wrapped-events.csv`, and `output/wrapped.html`. These are the machine-readable summary, the final included event grouping, and the interactive presentation respectively.
- **Optional image stage:** `render-png` writes `output/wrapped.png` from an existing `wrapped.html`.
- **Python distribution stage:** releases contain `gcal_analyser-<version>-py3-none-any.whl` and `gcal_analyser-<version>.tar.gz`.
- **Portable release stage:** releases contain `gcal-analyser-<version>-windows-x64.zip` and `gcal-analyser-<version>-macos-intel.zip`. Each archive contains the executable plus `config.toml`, `triaged-categories.csv`, and `README.md`.

## CI and releases

Pull requests and pushes to `main` run Pyink formatting checks, Pylint, pytest, and the JavaScript syntax check. There is no npm project or npm lint script in this repository. Pull requests receive one updated comment showing whether the `pyproject.toml` version changed and whether merging it will create a release.

A separate workflow runs on pushes to `main`. It compares the version before and after the push and, when the version changed or was introduced, runs tests and creates a `v<version>` release. Each release includes the wheel, source distribution, and portable archives for Windows x64 and Intel macOS. Existing tags are never overwritten. Portable archives are built with PyInstaller, while `uv build` continues to produce installable Python distributions.

Portable executables can also be built without publishing a release from **Actions → Portable builds → Run workflow**. The optional version input labels the ZIP archives; when omitted, the workflow uses the current `pyproject.toml` version. The resulting Windows x64 and Intel macOS ZIP files are downloadable from the workflow run's artifacts. Main-branch release runs use a concise run number in their title because GitHub Actions expressions cannot truncate the 40-character commit SHA in `run-name`; the complete SHA remains available in the run metadata.

## Privacy and limitations

- Reports contain event titles, times and available guest information. Anyone with access to the generated files can read them; do not share them unintentionally.
- Delete `token.json` if you want to revoke the locally stored OAuth session; this does not delete OAuth client credentials or generated reports.
- Categorization uses deterministic keyword rules and manual overrides only. HTML generation works without browser tooling, while PNG output requires the optional Playwright extra.
