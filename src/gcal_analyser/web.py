"""Private Vercel web interface for Google Calendar analysis."""

from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import os
import secrets
import time as timer
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cryptography.fernet import Fernet, InvalidToken
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from google.auth.transport.requests import AuthorizedSession
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from oauthlib.oauth2.rfc6749.errors import OAuth2Error
from requests.exceptions import RequestException

from gcal_analyser.analytics import build_summary
from gcal_analyser.categorize import (
    CategoryOverrides,
    load_config,
)
from gcal_analyser.google_calendar import (
    CALENDAR_LIST_SCOPE,
    SCOPES,
    fetch_events_with_credentials,
    list_calendars_with_credentials,
)
from gcal_analyser.models import CalendarEvent
from gcal_analyser.render import render_html
from gcal_analyser.resources import package_text
from gcal_analyser.theme import SHARED_THEME_CSS
from gcal_analyser.triage import (
    merge_review_decisions,
    render_triage_html,
    validate_review_submission,
)
from gcal_analyser.web_setup import (
    hosted_config_from_form as _hosted_config_from_form,
)
from gcal_analyser.web_setup import (
    validate_hosted_config as _validate_hosted_config,
)

_LOGGER = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)
_LOGGER.setLevel(logging.INFO)
_SESSION_COOKIE = "gcal_session"
_STATE_COOKIE = "gcal_oauth_state"
_WEB_SCOPES = [
    *SCOPES,
    CALENDAR_LIST_SCOPE,
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
]
_MAX_REQUEST_BYTES = 1_000_000
_SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; "
        "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
        "form-action 'self' https://accounts.google.com; base-uri 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}

app = FastAPI(
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


@app.middleware("http")
async def add_security_headers(
    request: Request,
    call_next: Any,
) -> Response:
    """Add request observability and privacy headers to every response."""
    request_id = uuid.uuid4().hex
    request.state.request_id = request_id
    started = timer.perf_counter()
    try:
        response = await call_next(request)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        _LOGGER.error(
            "Hosted request failed request_id=%s method=%s path=%s "
            "error_type=%s",
            request_id,
            request.method,
            request.url.path,
            type(exc).__name__,
        )
        raise
    for name, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    response.headers.setdefault("X-Request-ID", request_id)
    log_request = (
        _LOGGER.warning if response.status_code >= 400 else _LOGGER.info
    )
    log_request(
        "Hosted request completed request_id=%s method=%s path=%s "
        "status=%s duration_ms=%d",
        request_id,
        request.method,
        request.url.path,
        response.status_code,
        round((timer.perf_counter() - started) * 1000),
    )
    return response


@dataclass(frozen=True, slots=True)
class WebSettings:
    """Environment-backed settings required by the hosted application."""

    client_id: str
    client_secret: str
    session_secret: str
    base_url: str
    allowed_emails: frozenset[str]

    @property
    def redirect_uri(self) -> str:
        """Return the registered Google OAuth callback URI."""
        return f"{self.base_url}/auth/callback"

    @property
    def secure_cookies(self) -> bool:
        """Return whether cookies must be restricted to HTTPS."""
        return self.base_url.startswith("https://")

    @property
    def origin(self) -> str:
        """Return the configured application origin."""
        parsed = urlsplit(self.base_url)
        return f"{parsed.scheme}://{parsed.netloc}"


def _settings() -> WebSettings:
    """Read and validate the deployed application's required settings."""
    values = {
        "GOOGLE_CLIENT_ID": os.getenv("GOOGLE_CLIENT_ID", "").strip(),
        "GOOGLE_CLIENT_SECRET": os.getenv("GOOGLE_CLIENT_SECRET", "").strip(),
        "SESSION_SECRET": os.getenv("SESSION_SECRET", "").strip(),
        "APP_BASE_URL": os.getenv("APP_BASE_URL", "").rstrip("/"),
        "ALLOWED_EMAILS": os.getenv("ALLOWED_EMAILS", "").strip(),
    }
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise HTTPException(
            status_code=503,
            detail=(
                "Missing Vercel environment variables: " f"{', '.join(missing)}"
            ),
        )
    base_url = values["APP_BASE_URL"]
    parsed_url = urlsplit(base_url)
    if (
        parsed_url.scheme not in {"http", "https"}
        or not parsed_url.netloc
        or parsed_url.path
        or parsed_url.query
        or parsed_url.fragment
    ):
        raise HTTPException(503, "APP_BASE_URL must be an absolute URL.")
    if len(values["SESSION_SECRET"]) < 32:
        raise HTTPException(
            503, "SESSION_SECRET must contain at least 32 characters."
        )
    allowed_emails = frozenset(
        email.strip().casefold()
        for email in values["ALLOWED_EMAILS"].split(",")
        if email.strip()
    )
    if not allowed_emails:
        raise HTTPException(
            503, "ALLOWED_EMAILS must contain an email address."
        )
    return WebSettings(
        client_id=values["GOOGLE_CLIENT_ID"],
        client_secret=values["GOOGLE_CLIENT_SECRET"],
        session_secret=values["SESSION_SECRET"],
        base_url=base_url,
        allowed_emails=allowed_emails,
    )


def _fernet(settings: WebSettings) -> Fernet:
    """Derive a Fernet key from the deployment session secret."""
    digest = hashlib.sha256(settings.session_secret.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _encrypt(
    settings: WebSettings,
    value: dict[str, Any],
) -> str:
    """Encrypt a JSON value for an HttpOnly browser cookie."""
    encoded = json.dumps(value, separators=(",", ":")).encode("utf-8")
    return _fernet(settings).encrypt(encoded).decode("ascii")


def _decrypt(
    settings: WebSettings,
    value: str,
    max_age: int = 86_400,
) -> dict[str, Any]:
    """Decrypt and validate an application cookie value."""
    try:
        decoded = _fernet(settings).decrypt(value.encode("ascii"), ttl=max_age)
        result = json.loads(decoded)
    except (InvalidToken, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            401, "The session is invalid; sign in again."
        ) from exc
    if not isinstance(result, dict):
        _LOGGER.warning("Hosted session payload rejected reason=not-object")
        raise HTTPException(401, "The session is invalid; sign in again.")
    return result


def _oauth_flow(
    settings: WebSettings,
    state: str | None = None,
    code_verifier: str | None = None,
) -> Flow:
    """Create the Google authorization-code flow for the hosted callback."""
    client_config = {
        "web": {
            "client_id": settings.client_id,
            "client_secret": settings.client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }
    return Flow.from_client_config(
        client_config,
        scopes=_WEB_SCOPES,
        state=state,
        redirect_uri=settings.redirect_uri,
        code_verifier=code_verifier,
    )


def _session(
    request: Request,
    settings: WebSettings,
) -> tuple[str, Credentials]:
    """Load and validate the encrypted per-user Google session."""
    cookie = request.cookies.get(_SESSION_COOKIE)
    if not cookie:
        raise HTTPException(401, "Sign in with Google to continue.")
    data = _decrypt(settings, cookie)
    email = str(data.get("email", "")).casefold()
    credentials_json = data.get("credentials")
    if not _is_allowed_email(email, settings) or not isinstance(
        credentials_json, str
    ):
        _LOGGER.warning(
            "Hosted session authorization rejected allowed_email=%s "
            "credentials_present=%s",
            _is_allowed_email(email, settings),
            isinstance(credentials_json, str),
        )
        raise HTTPException(403, "This Google account is not permitted.")
    try:
        credentials = Credentials.from_authorized_user_info(
            json.loads(credentials_json), _WEB_SCOPES
        )
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            401, "The session is invalid; sign in again."
        ) from exc
    return email, credentials


def _is_allowed_email(email: str, settings: WebSettings) -> bool:
    """Return whether a normalized email is explicitly permitted."""
    return email.casefold() in settings.allowed_emails


def _set_session_cookie(
    response: Response,
    settings: WebSettings,
    email: str,
    credentials: Credentials,
) -> None:
    """Store refreshed Google credentials in an encrypted HttpOnly cookie."""
    encoded = _encrypt(
        settings,
        {"email": email, "credentials": credentials.to_json()},
    )
    if len(encoded) > 3_800:
        _LOGGER.error(
            "Encrypted session cookie exceeds safe browser limit bytes=%d",
            len(encoded),
        )
        raise HTTPException(
            503, "The Google session is too large; sign in again and retry."
        )
    response.set_cookie(
        _SESSION_COOKIE,
        encoded,
        max_age=86_400,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
    )


def _remember_oauth_state(
    request: Request,
    settings: WebSettings,
    state: str,
    code_verifier: str,
) -> str:
    """Append PKCE state to the browser's short-lived OAuth attempt list."""
    attempts: list[dict[str, str]] = []
    cookie = request.cookies.get(_STATE_COOKIE)
    if cookie:
        try:
            saved = _decrypt(settings, cookie, max_age=600)
            previous = saved.get("attempts", [])
            if isinstance(previous, list):
                attempts.extend(
                    item
                    for item in previous
                    if isinstance(item, dict)
                    and isinstance(item.get("state"), str)
                    and isinstance(item.get("code_verifier"), str)
                )
        except HTTPException:
            pass
    attempts.append({"state": state, "code_verifier": code_verifier})
    return _encrypt(settings, {"attempts": attempts[-5:]})


def _oauth_attempt(
    request: Request,
    settings: WebSettings,
    returned_state: str,
) -> str | None:
    """Return the PKCE verifier for a recent matching OAuth state."""
    cookie = request.cookies.get(_STATE_COOKIE)
    if not cookie:
        return None
    saved = _decrypt(settings, cookie, max_age=600)
    attempts = saved.get("attempts", [])
    if not isinstance(attempts, list):
        return None
    for attempt in attempts:
        if (
            isinstance(attempt, dict)
            and isinstance(attempt.get("state"), str)
            and isinstance(attempt.get("code_verifier"), str)
            and secrets.compare_digest(returned_state, attempt["state"])
        ):
            return attempt["code_verifier"]
    return None


def _refresh_credentials(credentials: Credentials) -> None:
    """Refresh an expired Google session when a refresh token is available."""
    try:
        if credentials.expired and credentials.refresh_token:
            credentials.refresh(GoogleRequest())
    except Exception as exc:  # pylint: disable=broad-exception-caught
        _LOGGER.warning(
            "Google credential refresh failed error_type=%s",
            type(exc).__name__,
        )
        raise HTTPException(
            401, "Google authorization expired; sign in again."
        ) from exc
    if not credentials.valid:
        raise HTTPException(401, "Google authorization expired; sign in again.")


def _load_config_for_year(
    year: int,
    hosted_changes: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Load and validate hosted configuration for one calendar year."""
    if not 2000 <= year <= 2100:
        raise HTTPException(422, "Choose a year between 2000 and 2100.")
    config_path = Path(__file__).resolve().parents[2] / "config.toml"
    try:
        config = load_config(config_path)
    except (OSError, ValueError) as exc:
        _LOGGER.exception("Hosted configuration could not be loaded.")
        raise HTTPException(
            503, "Calendar configuration is unavailable."
        ) from exc
    if hosted_changes is not None:
        config.update(_validate_hosted_config(hosted_changes))
    config["friend"] = "you"
    config["date_from"] = f"{year:04d}-01-01"
    config["date_to"] = f"{year:04d}-12-31"
    try:
        ZoneInfo(str(config["timezone"]))
    except ZoneInfoNotFoundError as exc:
        raise HTTPException(422, "Choose a valid IANA timezone.") from exc
    return config


def _time_bounds(config: dict[str, Any]) -> tuple[str, str]:
    """Convert a configured local date range into Google RFC3339 bounds."""
    zone = ZoneInfo(str(config["timezone"]))
    start = date.fromisoformat(str(config["date_from"]))
    end = date.fromisoformat(str(config["date_to"]))
    lower = datetime.combine(start, time.min, tzinfo=zone)
    upper = datetime.combine(end + timedelta(days=1), time.min, tzinfo=zone)
    return lower.isoformat(), upper.isoformat()


def _events(
    credentials: Credentials,
    config: dict[str, Any],
) -> list[CalendarEvent]:
    """Fetch and normalize a user's events without persisting data."""
    time_min, time_max = _time_bounds(config)
    started = timer.perf_counter()
    try:
        items = fetch_events_with_credentials(
            credentials,
            time_min,
            time_max,
            tuple(config.get("calendar_ids", ["primary"])),
        )
        events = [CalendarEvent.from_google(item) for item in items]
    except Exception as exc:  # pylint: disable=broad-exception-caught
        _LOGGER.error(
            "Google calendar fetch failed year=%s duration_ms=%d "
            "error_type=%s",
            config.get("date_from", "")[:4],
            round((timer.perf_counter() - started) * 1000),
            type(exc).__name__,
        )
        raise HTTPException(
            502, "Google Calendar could not be loaded; try again."
        ) from exc
    _LOGGER.info(
        "Google calendar fetch completed year=%s event_count=%d duration_ms=%d",
        config.get("date_from", "")[:4],
        len(events),
        round((timer.perf_counter() - started) * 1000),
    )
    return events


def _event_keys(events: list[CalendarEvent]) -> set[str]:
    """Return the event identities represented by the triage page."""
    return {
        event.override_key
        for event in events
        if event.status != "cancelled" and event.end >= event.start
    }


def _page(title: str, body: str, script: str = "") -> HTMLResponse:
    """Render the responsive private hosted application shell."""
    styles = (
        SHARED_THEME_CSS
        + """
* { box-sizing: border-box; }
body {
  margin: 0;
  min-height: 100vh;
  background: radial-gradient(circle at 82% 6%, var(--canvas-glow) 0,
      transparent 32%), linear-gradient(145deg, var(--canvas-start),
      var(--canvas-middle) 58%, var(--canvas-end));
  color: var(--ink);
  font: 16px/1.55 system-ui, -apple-system, BlinkMacSystemFont, sans-serif;
}
a { color: var(--violet); }
button, input, textarea { font: inherit; }
button {
  padding: 13px 20px;
  border: 0;
  border-radius: 999px;
  background: var(--violet);
  color: white;
  font-weight: 800;
  cursor: pointer;
}
button:disabled { cursor: wait; opacity: .65; }
a:focus-visible, button:focus-visible, input:focus-visible,
textarea:focus-visible {
  outline: 3px solid var(--violet);
  outline-offset: 3px;
}
.shell { width: min(960px, 100%); margin: auto; padding: clamp(20px, 5vw, 56px); }
.brand { display: flex; justify-content: space-between; gap: 16px;
  align-items: center; color: var(--indigo); font-weight: 800; }
.eyebrow { margin-top: 48px; color: var(--violet); font-size: .78rem;
  font-weight: 800; letter-spacing: .12em; text-transform: uppercase; }
h1 { margin: 10px 0 16px; color: var(--indigo); font-size: clamp(2rem,
  6vw, 4.6rem); letter-spacing: -.055em; line-height: 1.08; white-space: nowrap; }
.lede { max-width: 670px; color: var(--muted); font-size: 1.1rem; }
.card { margin: 28px 0; padding: clamp(20px, 4vw, 32px); border: 1px solid
  var(--purple-border); border-radius: 24px; background: var(--paper-surface);
  box-shadow: 0 20px 60px var(--purple-shadow); }
.steps { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px;
  margin: 26px 0; padding: 0; list-style: none; }
.steps li { padding: 12px; border-radius: 14px; background: var(--purple-surface);
  color: var(--muted); font-size: .87rem; }
.steps strong { display: block; color: var(--indigo); }
.setup-form { display: grid; grid-template-columns: 1fr; gap: 18px; }
.field { display: grid; gap: 7px; }
details { grid-column: 1 / -1; border: 1px solid var(--purple-border);
  border-radius: 14px; background: var(--purple-surface); }
summary { padding: 14px 16px; color: var(--indigo); font-weight: 800;
  cursor: pointer; }
.advanced-fields { display: grid; grid-template-columns: 1fr 1fr; gap: 18px;
  padding: 0 16px 18px; }
.field.wide, .form-actions { grid-column: 1 / -1; }
fieldset { min-width: 0; margin: 0; padding: 14px 16px; border: 1px solid
  var(--purple-border); border-radius: 14px; }
legend, label { color: var(--indigo); font-weight: 750; }
.calendar-list { display: grid; grid-template-columns: repeat(2, 1fr);
  gap: 8px 16px; margin: 6px 0 10px; }
.calendar-choice { display: flex; align-items: center; gap: 10px; padding: 10px;
  border-radius: 10px; background: var(--purple-surface); }
.calendar-choice input { width: auto; accent-color: var(--violet); }
.calendar-choice span { overflow-wrap: anywhere; }
input, textarea { width: 100%; padding: 12px 13px; border: 1px solid
  var(--purple-border); border-radius: 12px; background: var(--paper-surface);
  color: var(--ink); }
textarea { min-height: 150px; resize: vertical; }
small, .muted { color: var(--muted); }
.form-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 14px;
  margin-top: 8px; }
.status { min-height: 1.6em; color: var(--muted); }
.privacy { border-left: 4px solid var(--teal-ink); background: var(--teal-surface);
  border-radius: 8px; padding: 14px 18px; color: var(--teal-ink); }
@media (max-width: 640px) {
  .steps, .advanced-fields, .calendar-list { grid-template-columns: 1fr; }
  .field.wide, .form-actions { grid-column: auto; }
  .brand { align-items: flex-start; }
}
"""
    )
    content = (
        '<!doctype html><html lang="en"><head>'
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{html.escape(title)}</title><style>{styles}</style></head>"
        f'<body><div class="shell">{body}</div>'
        f"<script>{script}</script></body></html>"
    )
    return HTMLResponse(content, headers=_SECURITY_HEADERS)


def _calendar_controls(credentials: Credentials) -> str:
    """Render selectable calendars available to the signed-in user."""
    try:
        calendars = list_calendars_with_credentials(credentials)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        _LOGGER.error(
            "Google calendar-list fetch failed error_type=%s",
            type(exc).__name__,
        )
        raise HTTPException(
            502, "Google calendars could not be loaded; sign in and try again."
        ) from exc

    choices = []
    for calendar in calendars:
        calendar_id = str(calendar.get("id", "")).strip()
        if not calendar_id:
            continue
        name = str(calendar.get("summary", calendar_id)).strip() or calendar_id
        primary = bool(calendar.get("primary")) or calendar_id == "primary"
        checked = " checked" if primary else ""
        choices.append(
            '<label class="calendar-choice">'
            f'<input type="checkbox" name="calendar_ids" '
            f'value="{html.escape(calendar_id, quote=True)}"{checked}>'
            f"<span>{html.escape(name)}"
            f'{" <small>(primary)</small>" if primary else ""}</span></label>'
        )
    if not choices:
        raise HTTPException(502, "Google did not return any usable calendars.")
    _LOGGER.info(
        "Google calendar list completed calendar_count=%d", len(choices)
    )
    return "".join(choices)


@app.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
    """Show sign-in or the authorized per-run setup page."""
    try:
        settings = _settings()
        email, credentials = _session(request, settings)
    except HTTPException as exc:
        if exc.status_code != 401:
            raise
        return _page(
            "Sign in",
            '<header class="brand"><span>GCal Analyser</span>'
            '<span class="muted">Private calendar insights</span></header>'
            '<main><div class="eyebrow">Your year, reviewed by you</div>'
            "<h1>See where your<br>calendar time went.</h1>"
            '<p class="lede">Connect read-only Google Calendar access, adjust '
            "your categories, review event assignments, then generate a "
            "private Wrapped-style report.</p>"
            '<ol class="steps"><li><strong>01</strong>Sign in securely</li>'
            "<li><strong>02</strong>Configure your run</li>"
            "<li><strong>03</strong>Review categories</li>"
            "<li><strong>04</strong>Explore your year</li></ol>"
            '<div class="card"><form action="/auth/login" method="get">'
            '<button type="submit">Sign in with Google</button></form>'
            '<p class="privacy"><strong>Private by design:</strong> calendar '
            "events and reports are not stored in a hosted database. "
            "Google tokens remain in an encrypted browser session cookie."
            "</p></div></main>",
        )

    _refresh_credentials(credentials)
    calendar_controls = _calendar_controls(credentials)
    config = _load_config_for_year(date.today().year)
    category_text = ", ".join(config["shared_categories"])
    rules_text = "\n".join(
        f"{category} = {', '.join(keywords)}"
        for category, keywords in config.get("category_rules", {}).items()
    )
    loading_script = """
const setupForm = document.querySelector('#setup-form');
setupForm.addEventListener('submit', () => {
  setupForm.setAttribute('aria-busy', 'true');
  const button = setupForm.querySelector('button[type="submit"]');
  button.disabled = true;
  button.textContent = 'Loading calendar…';
  document.querySelector('#setup-status').textContent =
    'Connecting to Google Calendar. Keep this tab open; large calendars can take a moment.';
});
"""
    response = _page(
        "Set up your calendar analysis",
        '<header class="brand"><span>GCal Analyser</span>'
        '<a href="/auth/logout">Sign out</a></header>'
        '<main><div class="eyebrow">Google Calendar connected</div>'
        "<h1>Shape your analysis.</h1>"
        f'<p class="lede">Signed in as <strong>{html.escape(email)}</strong>. '
        "Change any setup value below for this run. Your defaults remain "
        "unchanged.</p>"
        '<section class="card"><form id="setup-form" class="setup-form" '
        'action="/triage" method="post">'
        '<fieldset class="field wide"><legend>Calendars to include</legend>'
        f'<div class="calendar-list">{calendar_controls}</div>'
        "<small>Select at least one. Only events from checked calendars and "
        "the chosen year are requested.</small></fieldset>"
        '<div class="field"><label for="year">Calendar year</label>'
        f'<input id="year" name="year" type="number" min="2000" max="2100" '
        f'value="{date.today().year}" inputmode="numeric" required>'
        "<small>Choose which 12-month calendar to analyse.</small></div>"
        '<div class="field wide"><label for="shared_categories">'
        "Shared categories</label>"
        '<input id="shared_categories" name="shared_categories" type="text" '
        f'value="{html.escape(category_text)}" maxlength="1000" required>'
        "<small>Comma-separated labels used to group reviewed events. Add or "
        "remove categories for this run.</small></div>"
        '<div class="field wide"><label for="category_rules">Automatic '
        "keyword rules</label>"
        '<textarea id="category_rules" name="category_rules" maxlength="12000">'
        f"{html.escape(rules_text)}</textarea>"
        "<small>One line per category: <code>health = gym, dentist, "
        "therapy</code>. Leave a category off to use no automatic rule.</small>"
        "</div>"
        "<details><summary>Advanced Configuration</summary>"
        '<div class="advanced-fields">'
        '<div class="field"><label for="timezone">Timezone</label>'
        f'<input id="timezone" name="timezone" type="text" maxlength="80" '
        f'value="{html.escape(str(config["timezone"]))}" required '
        'autocomplete="off"><small>Use an IANA timezone such as '
        "Europe/London or Australia/Sydney. Dates and times are analysed in "
        "this zone.</small></div>"
        '<div class="field"><label for="fragmented_day_event_threshold">'
        "Fragmented-day threshold</label>"
        '<input id="fragmented_day_event_threshold" '
        'name="fragmented_day_event_threshold" type="number" min="1" max="100" '
        f'value="{config["fragmented_day_event_threshold"]}" required>'
        "<small>Flag a day as fragmented when it reaches this many distinct "
        "timed events.</small></div></div></details>"
        '<div class="form-actions"><button type="submit">Load my '
        "calendar</button>"
        '<span id="setup-status" class="status" role="status" '
        'aria-live="polite"></span></div></form></section>'
        '<p class="privacy"><strong>Review before report:</strong> automatic '
        "rules are suggestions. You will confirm categories and exclusions "
        "before analysis.</p></main>",
        loading_script,
    )
    _set_session_cookie(response, settings, email, credentials)
    return response


@app.get("/auth/login")
def login(request: Request) -> RedirectResponse:
    """Start a Google OAuth authorization-code flow."""
    settings = _settings()
    candidates = _request_origin_candidates(request)
    if settings.origin not in candidates:
        _LOGGER.info(
            "Redirecting OAuth login to configured origin request_id=%s",
            getattr(request.state, "request_id", "unknown"),
        )
        return RedirectResponse(
            f"{settings.base_url}/auth/login", status_code=302
        )
    state = secrets.token_urlsafe(32)
    flow = _oauth_flow(settings)
    url, returned_state = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
        state=state,
    )
    response = RedirectResponse(url, status_code=302)
    response.set_cookie(
        _STATE_COOKIE,
        _remember_oauth_state(
            request, settings, returned_state, flow.code_verifier or ""
        ),
        max_age=600,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
    )
    return response


@app.get("/auth/callback")
def callback(request: Request) -> RedirectResponse:
    """Validate OAuth state and create the user's encrypted session."""
    settings = _settings()
    state = request.query_params.get("state")
    if not state:
        raise HTTPException(400, "The Google sign-in state is missing.")
    code_verifier = _oauth_attempt(request, settings, state)
    if not code_verifier:
        raise HTTPException(400, "The Google sign-in state did not match.")

    flow = _oauth_flow(settings, state, code_verifier)
    authorization_response = f"{settings.redirect_uri}?{request.url.query}"
    try:
        flow.fetch_token(authorization_response=authorization_response)
    except (OAuth2Error, RequestException, ValueError) as exc:
        _LOGGER.warning(
            "Google OAuth token exchange failed error_type=%s",
            type(exc).__name__,
        )
        raise HTTPException(502, "Google OAuth token exchange failed.") from exc
    credentials = flow.credentials
    try:
        userinfo = AuthorizedSession(credentials).get(
            "https://openidconnect.googleapis.com/v1/userinfo",
            timeout=10,
        )
    except RequestException as exc:
        _LOGGER.warning(
            "Google OAuth identity lookup failed error_type=%s",
            type(exc).__name__,
        )
        raise HTTPException(
            502, "Google OAuth identity lookup failed."
        ) from exc
    if userinfo.status_code != 200:
        raise HTTPException(
            502, "Google could not identify the signed-in user."
        )
    user = userinfo.json()
    email = str(user.get("email", "")).casefold()
    if user.get("email_verified") is not True:
        raise HTTPException(403, "Google has not verified this email address.")
    if not _is_allowed_email(email, settings):
        raise HTTPException(403, "This Google account is not permitted.")

    response = RedirectResponse(settings.base_url)
    _set_session_cookie(response, settings, email, credentials)
    response.delete_cookie(_STATE_COOKIE)
    return response


@app.get("/auth/logout")
def logout() -> RedirectResponse:
    """Delete the hosted application's encrypted session cookie."""
    response = RedirectResponse("/")
    response.delete_cookie(_SESSION_COOKIE)
    response.delete_cookie(_STATE_COOKIE)
    return response


def _request_origin_candidates(request: Request) -> set[str]:
    """Return public and forwarded origins represented by a Vercel request."""
    forwarded_proto = request.headers.get("x-forwarded-proto")
    forwarded_host = request.headers.get("x-forwarded-host")
    if forwarded_proto and forwarded_host:
        forwarded_proto = forwarded_proto.split(",", maxsplit=1)[0].strip()
        forwarded_host = forwarded_host.split(",", maxsplit=1)[0].strip()
    scope_server = request.scope.get("server")
    request_host = (
        f"{scope_server[0]}:{scope_server[1]}"
        if scope_server and scope_server[1] not in {80, 443}
        else scope_server[0]
        if scope_server
        else ""
    )
    request_origin = f"{request.scope.get('scheme', 'http')}://{request_host}"
    candidates = {request_origin}
    if forwarded_proto and forwarded_host:
        candidates.add(f"{forwarded_proto}://{forwarded_host}")
    host = request.headers.get("host")
    if host:
        candidates.add(
            f"{request.scope.get('scheme', 'http')}://"
            f"{host.split(',', 1)[0].strip()}"
        )
    return candidates


def _validate_origin(request: Request, settings: WebSettings) -> None:
    """Reject state-changing requests from another site origin."""
    origin = request.headers.get("origin")
    if not origin:
        return
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site == "same-origin":
        return
    forwarded_host = request.headers.get("x-forwarded-host")
    if forwarded_host:
        forwarded_host = forwarded_host.split(",", maxsplit=1)[0].strip()
    candidates = _request_origin_candidates(request) | {settings.origin}
    request_origin = next(iter(candidates), "unknown")
    if origin not in candidates:
        _LOGGER.warning(
            "Rejected cross-origin hosted request origin=%s expected=%s "
            "configured=%s forwarded_host=%s host=%s fetch_site=%s "
            "request_id=%s",
            origin,
            request_origin,
            settings.origin,
            forwarded_host,
            request.headers.get("host"),
            fetch_site,
            getattr(request.state, "request_id", "unknown"),
        )
        raise HTTPException(403, "The request origin is not permitted.")


def _render_triage(
    settings: WebSettings,
    email: str,
    credentials: Credentials,
    year: int,
    hosted_changes: dict[str, Any] | None = None,
) -> HTMLResponse:
    """Fetch events and render the reviewed setup for one request."""
    _refresh_credentials(credentials)
    config = _load_config_for_year(year, hosted_changes)
    events = _events(credentials, config)
    response = HTMLResponse(
        render_triage_html(
            events,
            config,
            CategoryOverrides(categories={}, excluded_keys=frozenset()),
        ),
        headers=_SECURITY_HEADERS,
    )
    _set_session_cookie(response, settings, email, credentials)
    return response


@app.get("/triage", response_class=HTMLResponse)
def triage(request: Request, year: int) -> HTMLResponse:
    """Render triage from defaults for backwards-compatible direct links."""
    settings = _settings()
    email, credentials = _session(request, settings)
    _validate_origin(request, settings)
    return _render_triage(settings, email, credentials, year)


@app.post("/triage", response_class=HTMLResponse)
async def triage_from_setup(request: Request) -> HTMLResponse:
    """Validate per-run setup and render the category review page."""
    settings = _settings()
    email, credentials = _session(request, settings)
    _validate_origin(request, settings)
    body = await request.body()
    if len(body) > 32_000:
        raise HTTPException(413, "The setup request is too large.")
    try:
        values = parse_qs(body.decode("utf-8"), keep_blank_values=True)
    except UnicodeDecodeError as exc:
        raise HTTPException(400, "The setup form is not valid UTF-8.") from exc
    try:
        year = int(values.get("year", [""])[0])
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, "The selected year is invalid.") from exc
    hosted_changes = _hosted_config_from_form(body)
    return _render_triage(
        settings,
        email,
        credentials,
        year,
        hosted_changes,
    )


@app.get("/triage.js")
def triage_script() -> Response:
    """Serve the shared category-review JavaScript."""
    return Response(
        package_text("triage.js"),
        media_type="text/javascript",
        headers=_SECURITY_HEADERS,
    )


def _complete_run_config(payload: dict[str, Any]) -> dict[str, Any]:
    """Extract and validate the setup snapshot used by one completion."""
    try:
        year = int(payload.pop("year", date.today().year))
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, "The selected year is invalid.") from exc
    return _load_config_for_year(year, payload.pop("config", None))


@app.post("/complete", response_class=HTMLResponse)
async def complete(request: Request) -> HTMLResponse:
    """Validate category decisions and return an unpersisted private report."""
    settings = _settings()
    _validate_origin(request, settings)
    body = await request.body()
    if not body or len(body) > _MAX_REQUEST_BYTES:
        raise HTTPException(413, "The review request is too large.")
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(400, "The review request is invalid JSON.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "The review request must be an object.")

    email, credentials = _session(request, settings)
    _refresh_credentials(credentials)
    config = _complete_run_config(payload)
    config["self_email"] = email
    events = _events(credentials, config)
    categories = set(config["shared_categories"]) | {"misc"}
    submission = validate_review_submission(
        payload, _event_keys(events), categories
    )
    overrides = merge_review_decisions(
        CategoryOverrides(categories={}, excluded_keys=frozenset()),
        _event_keys(events),
        submission,
    )
    summary = build_summary(events, config, overrides)
    _LOGGER.info(
        "Hosted report completed event_count=%d excluded_count=%d year=%s",
        summary["event_count"],
        summary["excluded_event_count"],
        config["date_from"][:4],
    )
    response = HTMLResponse(
        render_html(summary),
        headers=_SECURITY_HEADERS,
    )
    _set_session_cookie(response, settings, email, credentials)
    return response
