---
date: 2026-12-28
intention: Document the original local-first product scope, architecture,
and implementation plan.
---

# PLAN-001 — GCal Analyser Implementation

## Product goal

A local-first Python CLI that analyses a personal Google Calendar, supports ICS/JSON imports as an escape hatch, and generates static Wrapped-style HTML (with optional PNG slides). Reports contain personal event details and should be kept private. Each run reads fresh input and processes event data in memory; no persistent event cache, hosted backend, or database is required.

## Accepted decisions

- **Local-first, fresh runs:** Python CLI; event data is not persisted between runs. Generated reports and Google OAuth authentication state are separate intentional outputs.
- **Recurring events:** Fetch expanded instances (`singleEvents=True`) and paginate results. Normalize all sources into one event schema. Compute elapsed duration from original instants before converting to the configured display timezone.
- **Categorization:** Deterministic rules and explicit identity-based manual overrides. Events left without a category are omitted from the summary.
- **Analytics hygiene:** Keep all-day and multi-day events explicit; identify overlaps and fragmentation; preserve uncategorized remainder. Count each event's duration and flag overlaps rather than silently deduplicating time.
- **Presentation:** Analytics produce a summary JSON contract, which is rendered separately into static HTML and optionally PNG.
- **Distribution:** Designed for the user and a small group. Google OAuth testing-user flow is supported, with file import as an escape hatch.
- **Identity:** Deterministic rules classify each event independently. Standalone manual decisions use stable event IDs; recurring series use their series ID.
- **Local reports:** Wrapped exports include event titles, start times and available guests. Keep output files private.

## Confirmed initial configuration

- Shared categories: `relationships`, `family`, `health`, `career`,
  `self-care`, `travel`.
- Keep `Misc` as a separate fallback category.
- Date range, friend profile, and target timezone are configurable rather than hard-coded.

## Implementation phases

### 1. Foundation

Create a Python package managed with **uv**, including a CLI, editable configuration, report output layout, dependency metadata in `pyproject.toml` and `uv.lock`, and ignore rules for OAuth secrets, tokens, and private exports. Use typed domain objects and standard-library JSON/CSV where practical; avoid persistent event caches, a database, and heavyweight ML dependencies.

### 2. Import and normalize

Implement ICS/JSON imports first for an immediately usable, credential-free path. Add a Google Calendar read-only adapter with OAuth testing-user setup, expanded recurrence instances, pagination, and date bounds. Normalize timestamps, durations, all-day/multi-day semantics, recurrence IDs, and cancellation consistently.

### 3. Per-run privacy boundary

Keep normalized events in memory for the duration of one run and discard them when it exits. Keep OAuth tokens separate from event data. Generated reports and manual overrides may contain personal data and should remain private.

### 4. Categorization

Apply deterministic title rules independently per event. Manual CSV categories and exclusions use explicit source identity keys (`event:<id>` for standalone events and `series:<recurring-id>` for recurring instances), never title-only lookup.

### 5. Analytics and summary contract

Generate a versioned summary JSON containing event counts, event-hours, category shares, recurrence/fragmentation insights, overlap flags, and uncategorized remainder. Keep event-hours distinct from wall-clock time and document all-day/multi-day treatment.

### 6. Static Wrapped presentation

Render a self-contained, offline-capable HTML deck from summary JSON, with included events, dates and available guests under each category. Keep rendering decoupled from analytics. Format elapsed time as whole hours and minutes and capitalize category labels for presentation. Use the requested lavender palette (`#CCCCFF`, `#A3A3CC`, `#5C5C99`, `#292966`) with high-contrast neutrals as needed. Make PNG generation an optional extra so the basic workflow does not require browser tooling.

Each analysis opens a local HTML triage page by default; `--no-triage` skips it. The page shows a clickable 12-month preview, chronological date/time stamps, and all identified events. Deterministic rules produce preselected provisional categories; triage provides manual overrides. Unmatched events have an unchecked exclusion checkbox and are omitted if left without a category. Standalone same-title events remain independent by source ID; recurring instances share manual choices only by series ID. On proceed, decisions are persisted and the generated summary opens in the browser. All six shared categories plus `Misc` are selectable.

### 7. Documentation and operational polish

Document uv-based installation and commands, CLI usage, ICS/JSON formats, Google Cloud OAuth testing-user setup and read-only scope, credential placement, OAuth token revocation, local report sensitivity, category overrides, and optional rendering dependencies.

## Proposed package boundaries

- CLI and configuration loading
- Canonical event model and date/time utilities
- Import adapters: JSON, ICS, Google Calendar API
- In-memory per-run event processing
- Title normalization and categorization pipeline
- Analytics and versioned summary JSON
- Local report and data-handling boundary
- Static HTML renderer and optional PNG renderer
- Unit, adapter, and end-to-end tests

## Verification checklist

1. Test timezone and DST duration handling, all-day/multi-day events, recurrence IDs, cancellation/missing values, and importer parity.
2. Mock Google API pagination and recurrence expansion; verify read-only scopes and that secrets never enter output.
3. Test category precedence, CSV overrides, exclusions and uncategorized events.
4. Test overlap/fragmentation flags and ensure raw event-hours are not silently changed.
5. Test event and guest details in summary JSON and rendered HTML, including HTML escaping.
6. Run an end-to-end fixture flow from fresh import through in-memory categorization, analytics, and HTML generation; assert no event cache is written.

## MVP boundaries and deferred choices

- No persistent event cache, hosted service, database, embeddings, heavyweight ML, public sharing, or automatic email delivery.
- PNG rendering is optional; HTML is the baseline presentation output.
- Visual theme and ranking/story choices can be refined after the first fixture deck is generated. **Execution status:** The plan is documented and the local MVP implementation is complete; Google OAuth and PNG rendering are optional integrations.
