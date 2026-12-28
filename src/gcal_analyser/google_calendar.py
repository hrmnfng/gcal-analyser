"""Optional read-only Google Calendar API ingestion."""

from __future__ import annotations

from pathlib import Path
from typing import Any

SCOPES = ["https://www.googleapis.com/auth/calendar.events.readonly"]


def fetch_events_with_credentials(
    credentials: Any,
    time_min: str | None,
    time_max: str | None,
) -> list[dict[str, Any]]:
    """Fetch expanded events using supplied Google credentials."""
    # Load optional Google dependencies only when this integration is selected.
    # pylint: disable=import-outside-toplevel
    try:
        from google_auth_httplib2 import AuthorizedHttp  # pylint: disable=import-outside-toplevel
        from googleapiclient.discovery import build  # pylint: disable=import-outside-toplevel
        from httplib2 import Http  # pylint: disable=import-outside-toplevel
    except ImportError as exc:
        raise RuntimeError(
            "Google integration is optional; install the google extra with uv."
        ) from exc

    authorized_http = AuthorizedHttp(credentials, http=Http(timeout=30))
    service = build(
        "calendar", "v3", http=authorized_http, cache_discovery=False
    )
    items: list[dict[str, Any]] = []
    page_token: str | None = None
    while True:
        request_args: dict[str, Any] = {
            "calendarId": "primary",
            "singleEvents": True,
            "orderBy": "startTime",
            "maxResults": 2500,
            "pageToken": page_token,
        }
        if time_min:
            request_args["timeMin"] = time_min
        if time_max:
            request_args["timeMax"] = time_max
        response = service.events().list(**request_args).execute()  # pylint: disable=no-member
        items.extend(response.get("items", []))
        page_token = response.get("nextPageToken")
        if not page_token:
            break
    return items


def fetch_events(
    credentials_path: Path,
    token_path: Path,
    time_min: str | None,
    time_max: str | None,
) -> list[dict[str, Any]]:
    """Authorize a desktop client and fetch expanded events for a date range."""
    # Load optional Google dependencies only when this integration is selected.
    # pylint: disable=import-outside-toplevel,too-many-locals
    try:
        from google.auth.transport.requests import Request  # pylint: disable=import-outside-toplevel
        from google.oauth2.credentials import Credentials  # pylint: disable=import-outside-toplevel
        from google_auth_oauthlib.flow import InstalledAppFlow  # pylint: disable=import-outside-toplevel
    except ImportError as exc:
        raise RuntimeError(
            "Google integration is optional; install the google extra with uv."
        ) from exc

    if not credentials_path.is_file():
        raise FileNotFoundError(
            f"OAuth client credentials not found: {credentials_path}"
        )
    credentials = (
        Credentials.from_authorized_user_file(str(token_path), SCOPES)
        if token_path.exists()
        else None
    )
    if credentials and credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())
    if not credentials or not credentials.valid:
        flow = InstalledAppFlow.from_client_secrets_file(
            str(credentials_path), SCOPES
        )
        credentials = flow.run_local_server(port=0)
        token_path.write_text(credentials.to_json(), encoding="utf-8")

    return fetch_events_with_credentials(credentials, time_min, time_max)
