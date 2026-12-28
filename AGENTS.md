# Python Style Requirements

All Python code in this repository, including tests and scripts, must follow the
[Google Python Style Guide](https://google.github.io/styleguide/pyguide.html).

## Required practices

- Format with **Pyink**, Google's Black-based formatter, using an 80-character
  line length. Run `uv run pyink src tests` after Python changes and
  `uv run pyink --check src tests` to verify formatting.
- Use four spaces (never tabs), one statement per line, descriptive
  `lower_with_underscores` names, and double-quoted module/function/class
  docstrings with concise summaries. Keep lines at or below 80 characters
  except where the guide explicitly allows otherwise.
- Group imports as future, standard library, third-party, then project imports;
  sort each group. Import project modules by their full package path
  (for example, `from gcal_analyser import models`), not with relative imports.
- Add type annotations to public APIs and code where they improve clarity.
  Use explicit `T | None` for nullable values and avoid mutable default values.
- Prefer focused functions, clear error handling, context managers for
  resources, and tests for behavior. Do not use `assert` for runtime validation.
- Run `uv run pytest` after changes. Run Pylint on the changed Python files
  and address relevant findings; avoid broad or unexplained suppressions.

When these requirements conflict with older code, apply the guide to edited
code and bring surrounding Python code into alignment when practical. The
upstream style guide is authoritative if this document is unclear.

## Credential handling

- Never ask the user to provide or paste `credentials.json`, `token.json`, or
  their contents.
- Never open or inspect these files merely to configure, debug, or deploy the
  application.
- Treat these files as local secrets. Configure deployments only through
  provider-managed environment variables or interactive secret prompts.

## Planning documents

- Keep implementation plans and TODO/action plans in `plans/`.
- Name plans with an incrementing uppercase sequence, such as `PLAN-001.md`.
- Every plan must start with YAML frontmatter containing `date` in ISO
  `YYYY-MM-DD` format and a concise `intention`.
- Do not recreate root-level `PLAN.md` or `TODO.md` files.

## Git and deployment workflow

- Never commit or push changes directly to `main`.
- Make changes on a feature or fix branch and open a pull request targeting
  protected `preview` first.
- Allow repository checks and the Vercel Preview deployment to validate the
  `preview` pull request before merging it.
- Promote validated changes from `preview` to `main` only through a separate
  pull request; never target `main` directly from a feature branch.
- Do not bypass the pull-request workflow unless the user explicitly requests
  and confirms an emergency exception.

## Hosted gotchas

- Hosted analysis intentionally fetches the selected calendar year twice: once
  for triage and once for final report generation. This small-group deployment
  accepts that duplicate read-only API work to avoid adding persistent run-state
  storage and keep the hosting setup lightweight.

## Hosted application safety

- Never log OAuth tokens, session cookies, calendar titles, guest data, or raw
  Google API payloads. Keep hosted logs operational and privacy-safe.
- Keep calendar events and reports request-scoped. Any persistent hosted run
  storage requires explicit short expiry, encryption, and a documented cleanup
  boundary.
- Changes to OAuth scopes, cookie behavior, `APP_BASE_URL`, or Vercel runtime
  configuration require focused security and deployment tests.
- Validate Preview and Production origins, environment variables, and Google
  callback registrations separately before testing OAuth.
