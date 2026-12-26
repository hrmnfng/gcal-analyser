# GCal Analyser — Implementation Plan

## Product goal

A local-first Python CLI that analyses a personal Google Calendar, supports ICS/JSON imports as an escape hatch, and generates privacy-safe static Wrapped-style HTML (with optional PNG slides). Each run reads fresh input and processes event data in memory; no persistent event cache, hosted backend, or database is required.

## Accepted decisions

- **Local-first, fresh runs:** Python CLI; event data is not persisted between runs. Generated reports and Google OAuth authentication state are separate intentional outputs.
- **Recurring events:** Fetch expanded instances (`singleEvents=True`) and paginate results. Normalize all sources into one event schema. Compute elapsed duration from original instants before converting to the configured display timezone.
- **Categorization:** Deterministic rules, then explicit CSV overrides, then (if implemented) cached opt-in LLM categorization for unresolved event types; otherwise leave uncategorized. Any future LLM assignment cache must be opt-in and independently configurable.
- **Analytics hygiene:** Keep all-day and multi-day events explicit; identify overlaps and fragmentation; preserve uncategorized remainder. Count each event's duration and flag overlaps rather than silently deduplicating time.
- **Presentation:** Analytics produce a summary JSON contract, which is rendered separately into static HTML and optionally PNG.
- **Distribution:** Designed for the user and a small group. Google OAuth testing-user flow is supported, with file import as an escape hatch.
- **Friend-adaptive buckets:** Deterministic rules classify each event independently. Optional discovery can collapse recurring series, but standalone manual decisions use stable event IDs rather than title identity. Known friends use editable shared categories; new friends may discover a reusable per-friend taxonomy and optionally map to shared categories.
- **Privacy:** Wrapped exports omit raw titles, descriptions, locations, attendee data, and exact timestamps by default. Discovery sends only normalized/collapsed title, count, average duration, and recurrence indicator, and only after explicit opt-in.

## Confirmed initial configuration

- Shared categories: `relationships`, `family`, `health`, `career`, `self-care`.
- Start with these five; do not invent a sixth shared category. Keep uncategorized/Misc separate.
- Newly discovered per-friend taxonomies may contain six emergent labels; mappings to the shared five are optional.
- Date range, friend profile, and target timezone are configurable rather than hard-coded.

## Implementation phases

### 1. Foundation

Create a Python package managed with **uv**, including a CLI, editable configuration, report output layout, dependency metadata in `pyproject.toml` and `uv.lock`, and ignore rules for OAuth secrets, tokens, and private exports. Use typed domain objects and standard-library JSON/CSV where practical; avoid persistent event caches, a database, and heavyweight ML dependencies.

### 2. Import and normalize

Implement ICS/JSON imports first for an immediately usable, credential-free path. Add a Google Calendar read-only adapter with OAuth testing-user setup, expanded recurrence instances, pagination, and date bounds. Normalize timestamps, durations, all-day/multi-day semantics, recurrence IDs, and cancellation consistently.

### 3. Per-run privacy boundary

Keep normalized events in memory for the duration of one run and discard them when it exits. Do not write intermediate event JSON unless a future workflow specifically requires it, and then use a temporary directory. Keep OAuth tokens separate from event data. Centralize export redaction and minimize any discovery payload before it can leave the machine. External LLM use must be explicitly enabled; the initial implementation can expose the provider-neutral interface without choosing or calling a vendor.

### 4. Categorization and taxonomy

Apply deterministic title rules independently per event. Manual CSV categories and exclusions use explicit source identity keys (`event:<id>` for standalone events and `series:<recurring-id>` for recurring instances), never title-only lookup. Optional taxonomy discovery may collapse series instances, but must not merge unrelated one-off events solely because their titles match. Persist editable per-friend taxonomy JSON and category mappings. Keep title receipts independent of category assignments so taxonomy edits do not rewrite underlying counts.

### 5. Analytics and summary contract

Generate a versioned summary JSON containing event counts, event-hours, category shares, recurrence/fragmentation insights, overlap flags, and uncategorized remainder. Keep event-hours distinct from wall-clock time and document all-day/multi-day treatment.

### 6. Static Wrapped presentation

Render a self-contained, offline-capable HTML deck from summary JSON. Keep rendering decoupled from analytics and default to redacted content. Format elapsed time as whole hours and minutes and capitalize category labels for presentation. Use the requested lavender palette (`#CCCCFF`, `#A3A3CC`, `#5C5C99`, `#292966`) with high-contrast neutrals as needed. Make PNG generation an optional extra so the basic workflow does not require browser tooling. Support per-friend output and only aggregate group charts where mappings are valid.

Until an LLM reviewer is selected, each analysis opens a local HTML triage page by default; `--no-triage` skips it. The page shows a clickable 12-month preview, chronological date/time stamps, and all identified events. Deterministic rules produce preselected provisional categories; the triage selector is a human confirmation/override step, not a separate categorizer. Unmatched events start excluded. Standalone same-title events remain independent by source ID; recurring instances share manual choices only by series ID. The selector is disabled while excluded. On proceed, decisions are persisted to the configured overrides CSV and then the summary is generated. All six shared categories plus `Misc` are selectable. Treat the page as sensitive because it contains raw titles and timestamps; keep it local and do not share it. A future LLM should verify rule suggestions through this same review interface rather than silently changing assignments.

### 7. Documentation and operational polish

Document uv-based installation and commands, CLI usage, ICS/JSON formats, Google Cloud OAuth testing-user setup and read-only scope, credential placement, OAuth token revocation, privacy controls, category overrides, taxonomy review, and optional rendering dependencies. Provide clear errors and a preview/dry-run before external calls or export.

## Proposed package boundaries

- CLI and configuration loading
- Canonical event model and date/time utilities
- Import adapters: JSON, ICS, Google Calendar API
- In-memory per-run event processing
- Title normalization and categorization pipeline
- Analytics and versioned summary JSON
- Privacy/redaction boundary
- Static HTML renderer and optional PNG renderer
- Unit, adapter, and end-to-end tests

## Verification checklist

1. Test timezone and DST duration handling, all-day/multi-day events, recurrence IDs, cancellation/missing values, and importer parity.
2. Mock Google API pagination and recurrence expansion; verify read-only scopes and that secrets never enter output.
3. Test category precedence, CSV override behavior, any future opt-in taxonomy-assignment cache invalidation, uncategorized safety valve, and minimal discovery payload.
4. Test overlap/fragmentation flags and ensure raw event-hours are not silently changed.
5. Golden-test summary JSON and rendered HTML for privacy redaction.
6. Run an end-to-end fixture flow from fresh import through in-memory categorization, analytics, and HTML generation; assert no event cache is written.

## MVP boundaries and deferred choices

- No persistent event cache, hosted service, database, embeddings, heavyweight ML, public sharing, or automatic email delivery.
- LLM vendor/model selection is deferred behind a provider-neutral interface; no external LLM calls are made by default.
- PNG rendering is optional; HTML is the baseline presentation output.
- Visual theme and ranking/story choices can be refined after the first fixture deck is generated. **Execution status:** The plan is documented and the local MVP implementation is complete; Google OAuth and PNG rendering are optional integrations.
