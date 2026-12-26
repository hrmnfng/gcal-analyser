"""Private Vercel web interface for Google Calendar analysis."""

from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import os
import secrets
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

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
    SCOPES,
    fetch_events_with_credentials,
)
from gcal_analyser.models import CalendarEvent
from gcal_analyser.render import render_html
from gcal_analyser.resources import package_text
from gcal_analyser.triage import (
    merge_review_decisions,
    render_triage_html,
    validate_review_submission,
)

_LOGGER = logging.getLogger(__name__)
_SESSION_COOKIE = "gcal_session"
_STATE_COOKIE = "gcal_oauth_state"
_WEB_SCOPES = [
    *SCOPES,
    "openid",
    "email",
    "https://www.googleapis.com/auth/userinfo.email",
]
_MAX_REQUEST_BYTES = 1_000_000
_SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; "
        "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
        "form-action 'self'; base-uri 'none'"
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
    """Apply privacy and browser-isolation headers to every response."""
    response = await call_next(request)
    for name, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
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
    response.set_cookie(
        _SESSION_COOKIE,
        _encrypt(
            settings,
            {"email": email, "credentials": credentials.to_json()},
        ),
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
    if credentials.expired and credentials.refresh_token:
        credentials.refresh(GoogleRequest())
    if not credentials.valid:
        raise HTTPException(401, "Google authorization expired; sign in again.")


def _load_config_for_year(year: int) -> dict[str, Any]:
    """Load project configuration and constrain it to a valid calendar year."""
    if not 2000 <= year <= 2100:
        raise HTTPException(422, "Choose a year between 2000 and 2100.")
    config_path = Path(__file__).resolve().parents[2] / "config.toml"
    config = load_config(config_path)
    config["date_from"] = f"{year:04d}-01-01"
    config["date_to"] = f"{year:04d}-12-31"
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
    items = fetch_events_with_credentials(credentials, time_min, time_max)
    return [CalendarEvent.from_google(item) for item in items]


def _event_keys(events: list[CalendarEvent]) -> set[str]:
    """Return the event identities represented by the triage page."""
    return {
        event.override_key
        for event in events
        if event.status != "cancelled" and event.end >= event.start
    }


def _page(title: str, body: str) -> HTMLResponse:
    """Render a small private application shell."""
    content = (
        '<!doctype html><html lang="en"><head>'
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{html.escape(title)}</title>"
        "<style>body{font:16px system-ui;max-width:720px;margin:5rem auto;"
        "padding:0 1.5rem;color:#292966}button,input{font:inherit}"
        "button{padding:.8rem 1.2rem;border:0;border-radius:999px;"
        "background:#5c5c99;color:white}form{display:grid;gap:1rem;"
        "max-width:320px}input{padding:.7rem;border:1px solid #a3a3cc;"
        "border-radius:.6rem}.muted{color:#65657e}</style></head><body>"
        f"{body}</body></html>"
    )
    return HTMLResponse(content, headers=_SECURITY_HEADERS)


@app.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
    """Show a year selector for an authorized user or a sign-in page."""
    try:
        settings = _settings()
        email, _credentials = _session(request, settings)
    except HTTPException as exc:
        if exc.status_code != 401:
            raise
        return _page(
            "Sign in",
            "<main><h1>GCal Analyser</h1>"
            '<p class="muted">Private calendar analysis.</p>'
            '<form action="/auth/login" method="get">'
            '<button type="submit">Sign in with Google</button></form></main>',
        )
    current_year = date.today().year
    return _page(
        "Choose a year",
        "<main><h1>Choose a year</h1>"
        f'<p class="muted">Signed in as {html.escape(email)}. '
        '<a href="/auth/logout">Sign out</a></p>'
        '<form action="/triage" method="get">'
        '<label for="year">Calendar year</label>'
        f'<input id="year" name="year" type="number" min="2000" max="2100" '
        f'value="{current_year}" required>'
        '<button type="submit">Load my calendar</button></form></main>',
    )


@app.get("/auth/login")
def login(request: Request) -> RedirectResponse:
    """Start a Google OAuth authorization-code flow."""
    settings = _settings()
    request_origin = f"{request.url.scheme}://{request.url.netloc}"
    if request_origin != settings.origin:
        return RedirectResponse(f"{settings.base_url}/auth/login")
    state = secrets.token_urlsafe(32)
    flow = _oauth_flow(settings)
    url, returned_state = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
        state=state,
    )
    response = RedirectResponse(url)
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
        _LOGGER.exception("Google OAuth token exchange failed.")
        raise HTTPException(502, "Google OAuth token exchange failed.") from exc
    credentials = flow.credentials
    try:
        userinfo = AuthorizedSession(credentials).get(
            "https://openidconnect.googleapis.com/v1/userinfo",
            timeout=10,
        )
    except RequestException as exc:
        _LOGGER.exception("Google OAuth identity lookup failed.")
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


@app.get("/triage", response_class=HTMLResponse)
def triage(request: Request, year: int) -> HTMLResponse:
    """Fetch private events and render the category review page."""
    settings = _settings()
    _email, credentials = _session(request, settings)
    _refresh_credentials(credentials)
    config = _load_config_for_year(year)
    events = _events(credentials, config)
    response = HTMLResponse(
        render_triage_html(
            events,
            config,
            CategoryOverrides(categories={}, excluded_keys=frozenset()),
        ),
        headers=_SECURITY_HEADERS,
    )
    _set_session_cookie(
        response,
        settings,
        str(_email),
        credentials,
    )
    return response


@app.get("/triage.js")
def triage_script() -> Response:
    """Serve the shared category-review JavaScript."""
    return Response(
        package_text("triage.js"),
        media_type="text/javascript",
        headers=_SECURITY_HEADERS,
    )


@app.post("/complete", response_class=HTMLResponse)
async def complete(request: Request) -> HTMLResponse:
    """Validate category decisions and return an unpersisted private report."""
    settings = _settings()
    origin = request.headers.get("origin")
    if origin and origin != settings.origin:
        raise HTTPException(403, "The request origin is not permitted.")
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
    try:
        year = int(payload.pop("year", date.today().year))
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, "The selected year is invalid.") from exc
    config = _load_config_for_year(year)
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
    response = HTMLResponse(
        render_html(build_summary(events, config, overrides)),
        headers=_SECURITY_HEADERS,
    )
    _set_session_cookie(response, settings, email, credentials)
    return response
