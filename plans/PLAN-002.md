---
date: 2026-12-28
intention: Track hosted Vercel UX, configuration, reliability, logging, and
deployment optimisation work.
---

# PLAN-002 — Hosted Vercel Optimisation

Scope: improve hosted UX, configuration, reliability, observability, and
deployment verification without weakening the local-first privacy boundary.

Implementation decision: request-only hosting was selected. Durable
cross-request run state, background jobs, and true server-side progress remain
deferred until a storage service is explicitly approved.

## P0 — Hosted execution reliability

- [ ] Define hosted run lifecycle and ownership.
  - Fetch and normalize calendar events once per run.
  - Reuse the same event snapshot for triage and completion.
  - Keep run state short-lived and protected; do not persist reports or raw
    calendar data beyond the active run.
  - Document expiry, cleanup, and behavior after an expired run.
- [x] Add bounded Google Calendar request timeouts.
- [ ] Add pagination/event-count safeguards suitable for Vercel execution
  limits. Requires measured production event sizes and duration.
- [x] Add explicit error handling for Google network, authorization,
  configuration, timezone, and missing-dependency failures.
- [x] Return user-safe recovery messages for Google fetch failures instead of
  raw upstream details.
- [ ] Ensure submitted event keys always belong to the original run snapshot.
  Deferred with request-only design because the final report refetches data.

## P0 — Progress and browser reliability

- [ ] Replace synchronous `/triage` loading with a progress-capable flow.
  - Show setup/loading UI before long Google work completes.
  - Expose bounded status updates through polling or another Vercel-compatible
    mechanism.
  - Show success, retryable failure, authorization failure, and expired-run
    states distinctly.
- [x] Add completion request timeout using `AbortController`.
- [x] Preserve triage selections when completion fails and provide retry.
- [ ] Replace `document.open()`/`document.write()` report replacement with a
  controlled navigation or report container. Request-only report generation
  currently returns the complete HTML document from one request.
- [ ] Test current supported iOS Safari and Intel Mac browsers against OAuth,
  triage loading, progress updates, completion, and retry behavior.
- [x] Add narrow legacy-Safari compatibility fixes for progress code:
  `replaceChildren`, optional chaining, numeric separators, and absent
  `AbortController`. Root cause still requires real Vercel/browser reproduction.

## P1 — Dynamic hosted setup configuration

- [x] Add setup page after Google OAuth and before triage.
- [x] Allow users to configure, for the current run:
  - [x] Calendar year.
  - [x] Timezone.
  - [x] Shared categories.
  - [x] Keyword rules per category.
  - [x] Fix hosted friend/profile value to `you` rather than exposing a field.
  - [x] Fragmented-day event threshold.
- [x] Validate configuration server-side.
  - [x] Restrict timezone values to valid IANA zones.
  - [x] Reject empty/duplicate/invalid categories.
  - [x] Bound category, rule, keyword, and request sizes.
  - [x] Prevent category rules from referring to unknown categories.
- [x] Keep submitted configuration scoped to the active run unless persistent
  preferences are explicitly introduced later.
- [x] Add tests for valid and malformed configuration. Size-limit and hosted
  integration tests remain part of deployment smoke coverage.

## P1 — Landing-page UI/UX

- [x] Redesign `src/gcal_analyser/web.py` landing page using shared theme
  tokens/styles from the existing triage/report presentation.
- [x] Explain hosted flow clearly: sign in, configure, review, generate.
- [x] Explain privacy boundary and that calendar data is not retained as a
  report/database.
- [x] Add responsive layout and accessible focus/label/status states.
- [x] Keep the setup headline on one line and prevent oversized line overlap.
- [ ] Add clear states for signed out, signed in, expired session, failed
  Google fetch, and unavailable deployment configuration.
- [x] Add loading feedback for calendar fetch and report generation.
- [x] Add summary insights for common weekday/hour/window and attendee email
  frequency/time.
- [x] Let hosted users select which accessible calendars to include. Keep the
  primary calendar selected by default and request only selected IDs.
- [ ] Verify mobile layout without exposing event data in unnecessary browser
  history, URLs, or logs.

## P1 — Logging and observability

- [x] Add privacy-safe request/correlation IDs.
- [x] Log route, status, duration, and unhandled failure context for hosted
  requests.
- [x] Log Google fetch duration and event count without logging titles, guests,
  tokens, cookies, or raw API payloads. Per-page counts are still unavailable.
- [x] Log safe OAuth and credential-refresh failure context. Run expiry is not
  applicable to request-only hosting.
- [ ] Add timeout-risk warnings before hosted execution limits are reached.
- [ ] Confirm Vercel log output is useful for diagnosing iOS/Mac reports.
- [x] Add focused redaction checks for credential and Google failure content.
- [x] Enable hosted INFO logging and emit warning-level entries for failed
  requests while retaining request IDs and durations.
- [x] Add privacy-safe completion totals to distinguish successful report
  generation in Vercel logs.

## P1 — Session and cookie hardening

- [x] Enforce a conservative encrypted session-cookie size limit and log
  overflow without cookie contents. Add a direct large-token fixture later.
- [ ] Investigate browser/proxy behavior when credential cookies approach the
  4 KB limit.
- [ ] Prefer an opaque short-lived session ID with protected server-side state
  if cookie size or credential rotation makes cookie storage unreliable.
- [x] Preserve HttpOnly, Secure, SameSite, expiry, origin, and allow-list
  protections during the session-cookie limit change.
- [x] Add cookie-overflow and invalid-session tests. Re-auth recovery remains a
  browser/deployment check.

## P1 — Vercel integration and deployment

- [ ] Confirm Vercel discovers and imports `app.py` reliably in Preview and
  Production.
- [ ] Decide whether explicit `vercel.json` runtime/function settings are
  needed; add only settings required by measured execution behavior.
- [ ] Verify function duration and memory limits against large calendars.
- [ ] Configure separate Preview and Production values for:
  - [ ] `APP_BASE_URL`.
  - [ ] Google OAuth redirect URI.
  - [ ] Required Vercel environment variables.
- [ ] Verify stable branch Preview URL behavior and reject accidental
  Preview-to-Production OAuth mixing.
- [x] Add hosted smoke tests for:
  - [x] App import and middleware behavior.
  - [x] Security headers and request IDs.
  - [x] Missing environment variables.
  - [x] Invalid `APP_BASE_URL`.
  - [ ] Sanitized OAuth callback failure responses.
  - [ ] Preview/Production origin handling.
- [ ] Add or document a Vercel Preview deployment check in pull requests.
- [x] Confirm `.vercelignore` excludes local credentials, tokens, reports,
  personal overrides, and tests.

## P2 — Repository guidance and maintenance

- [x] Extend `AGENTS.md` with hosted-data, logging, OAuth/cookie, and Vercel
  configuration safety rules.
- [ ] Keep all deployment changes on feature/fix branches and validate through
  pull requests and Preview deployments.
- [ ] Add regression coverage for each fixed hosted failure before merging.
- [x] Update README with setup flow, request-only progress limits, and safe
  timeout behavior. Browser verification remains a manual deployment task.
- [ ] Correct `bugfix/vercal-ux` branch spelling if the branch is intended to be
  renamed; this has no runtime effect.

## Verification gate

- [x] `uv run pyink --check src tests`
- [x] `uv run pylint src/gcal_analyser tests`
- [x] `uv run pytest`
- [x] `node --check src/gcal_analyser/triage.js`
- [x] Hosted unit smoke tests pass with safe fake settings. Vercel Preview is
  still required for deployment validation.
- [ ] Vercel Preview manually tested on desktop, iOS Safari, and Intel Mac.
- [ ] Confirm no credentials, cookies, raw calendar data, or generated private
  reports appear in logs, URLs, committed files, or deployment artifacts.

## Explicit non-goals

- No public calendar sharing.
- No persistent calendar-event database or report store.
- No automatic email delivery.
- No speculative frontend framework or dependency migration.
- No browser-specific workaround until the underlying hosted failure is
  reproduced and identified.
