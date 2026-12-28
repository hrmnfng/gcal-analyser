"""Security and session tests for the hosted Vercel interface."""

from __future__ import annotations

# Descriptive pytest test names serve as the scenario documentation.
# pylint: disable=missing-function-docstring

import asyncio
from unittest.mock import Mock

import googleapiclient.discovery
import pytest
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse

from gcal_analyser import web
from gcal_analyser.google_calendar import fetch_events_with_credentials
from gcal_analyser.web import (
    _oauth_attempt,
    _remember_oauth_state,
    _STATE_COOKIE,
    _WEB_SCOPES,
    WebSettings,
    _decrypt,
    _encrypt,
    _events,
    _hosted_config_from_form,
    _validate_origin,
    _is_allowed_email,
    _load_config_for_year,
    _set_session_cookie,
    _settings,
    _validate_hosted_config,
)


SETTINGS = WebSettings(
    client_id="client-id",
    client_secret="client-secret",
    session_secret="a-long-test-session-secret-with-32-chars",
    base_url="https://calendar.example.vercel.app",
    allowed_emails=frozenset({"first@example.com", "second@example.com"}),
)


def test_web_settings_reports_missing_vercel_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
        "SESSION_SECRET",
        "APP_BASE_URL",
        "ALLOWED_EMAILS",
    ):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(HTTPException) as exc_info:
        _settings()

    assert exc_info.value.status_code == 503
    assert "GOOGLE_CLIENT_ID" in str(exc_info.value.detail)


def test_web_settings_rejects_non_origin_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    values = {
        "GOOGLE_CLIENT_ID": "client-id",
        "GOOGLE_CLIENT_SECRET": "client-secret",
        "SESSION_SECRET": "a-long-test-session-secret-with-32-chars",
        "APP_BASE_URL": "https://calendar.example/path",
        "ALLOWED_EMAILS": "first@example.com",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(HTTPException) as exc_info:
        _settings()

    assert exc_info.value.status_code == 503


def test_web_oauth_requests_google_canonical_email_scope() -> None:
    assert "email" not in _WEB_SCOPES
    assert "https://www.googleapis.com/auth/userinfo.email" in _WEB_SCOPES
    assert (
        "https://www.googleapis.com/auth/calendar.calendarlist.readonly"
        in _WEB_SCOPES
    )


def test_web_allow_list_is_explicit_and_case_insensitive() -> None:
    assert _is_allowed_email("FIRST@example.com", SETTINGS)
    assert not _is_allowed_email("stranger@example.com", SETTINGS)


def test_web_session_cookie_round_trip_does_not_expose_plaintext() -> None:
    encoded = _encrypt(
        SETTINGS,
        {"email": "first@example.com", "credentials": "private-refresh-token"},
    )

    assert "private-refresh-token" not in encoded
    assert _decrypt(SETTINGS, encoded) == {
        "email": "first@example.com",
        "credentials": "private-refresh-token",
    }


def test_web_session_cookie_rejects_tampering() -> None:
    encoded = _encrypt(SETTINGS, {"email": "first@example.com"})
    tampered = ("A" if encoded[0] != "A" else "B") + encoded[1:]

    with pytest.raises(HTTPException) as exc_info:
        _decrypt(SETTINGS, tampered)
    assert exc_info.value.status_code == 401


def test_web_session_cookie_rejects_browser_oversized_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    credentials = Mock()
    credentials.to_json.return_value = "x" * 5_000

    with pytest.raises(HTTPException) as exc_info:
        _set_session_cookie(
            HTMLResponse("ok"),
            SETTINGS,
            "first@example.com",
            credentials,
        )

    assert exc_info.value.status_code == 503
    assert "x" * 100 not in caplog.text


def test_web_oauth_state_supports_multiple_recent_attempts() -> None:
    first_request = Request({"type": "http", "headers": []})
    first_cookie = _remember_oauth_state(
        first_request, SETTINGS, "state-one", "verifier-one"
    )
    second_request = Request(
        {
            "type": "http",
            "headers": [
                (b"cookie", f"{_STATE_COOKIE}={first_cookie}".encode("ascii"))
            ],
        }
    )
    second_cookie = _remember_oauth_state(
        second_request, SETTINGS, "state-two", "verifier-two"
    )
    callback_request = Request(
        {
            "type": "http",
            "headers": [
                (b"cookie", f"{_STATE_COOKIE}={second_cookie}".encode("ascii"))
            ],
        }
    )

    assert (
        _oauth_attempt(callback_request, SETTINGS, "state-one")
        == "verifier-one"
    )
    assert (
        _oauth_attempt(callback_request, SETTINGS, "state-two")
        == "verifier-two"
    )
    assert _oauth_attempt(callback_request, SETTINGS, "unknown") is None


def test_google_fetch_uses_only_selected_calendars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested_calendar_ids = []
    service = Mock()
    events_resource = service.events.return_value

    def build_request(**kwargs: object) -> Mock:
        requested_calendar_ids.append(str(kwargs["calendarId"]))
        request = Mock()
        request.execute.return_value = {
            "items": [{"id": "event-id", "recurringEventId": "series"}]
        }
        return request

    events_resource.list.side_effect = build_request
    monkeypatch.setattr(
        googleapiclient.discovery,
        "build",
        lambda *_args, **_kwargs: service,
    )

    items = fetch_events_with_credentials(
        Mock(),
        "2026-01-01T00:00:00+00:00",
        "2027-01-01T00:00:00+00:00",
        ("primary", "team@example.com"),
    )

    assert requested_calendar_ids == ["primary", "team@example.com"]
    assert items[0]["id"] == "event-id"
    assert items[1]["id"] == "team@example.com:event-id"
    assert items[1]["recurringEventId"] == "team@example.com:series"


def test_web_login_uses_google_for_forwarded_production_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(web, "_settings", lambda: SETTINGS)
    request = Request(
        {
            "type": "http",
            "path": "/auth/login",
            "scheme": "http",
            "server": ("internal.vercel", 80),
            "headers": [
                (b"x-forwarded-proto", b"https"),
                (b"x-forwarded-host", b"calendar.example.vercel.app"),
            ],
        }
    )
    authorization_url = "https://accounts.google.com/o/oauth2/auth?state=test"
    flow = Mock()
    flow.authorization_url.return_value = (authorization_url, "test")
    flow.code_verifier = "verifier"
    monkeypatch.setattr(web, "_oauth_flow", lambda *_args: flow)
    monkeypatch.setattr(
        web, "_remember_oauth_state", lambda *_args: "encrypted-state"
    )

    response = web.login(request)

    assert response.status_code == 302
    assert response.headers["location"] == authorization_url


def test_web_origin_accepts_same_origin_fetch_metadata() -> None:
    request = Request(
        {
            "type": "http",
            "path": "/triage",
            "scheme": "https",
            "server": ("internal.vercel", 443),
            "headers": [
                (b"origin", b"https://unique-preview-deployment.vercel.app"),
                (b"sec-fetch-site", b"same-origin"),
            ],
        }
    )

    _validate_origin(request, SETTINGS)


def test_web_origin_accepts_current_vercel_preview_alias() -> None:
    request = Request(
        {
            "type": "http",
            "scheme": "http",
            "server": ("internal.vercel", 80),
            "headers": [
                (b"origin", b"https://branch-preview.vercel.app"),
                (b"x-forwarded-proto", b"https"),
                (b"x-forwarded-host", b"branch-preview.vercel.app"),
            ],
        }
    )

    _validate_origin(request, SETTINGS)


def test_web_origin_accepts_comma_separated_vercel_forwarding() -> None:
    request = Request(
        {
            "type": "http",
            "path": "/triage",
            "scheme": "http",
            "server": ("internal.vercel", 80),
            "headers": [
                (b"origin", b"https://branch-preview.vercel.app"),
                (b"x-forwarded-proto", b"https, http"),
                (b"x-forwarded-host", b"branch-preview.vercel.app, internal"),
            ],
        }
    )

    _validate_origin(request, SETTINGS)


def test_web_origin_rejects_another_site() -> None:
    request = Request(
        {
            "type": "http",
            "path": "/triage",
            "scheme": "https",
            "server": ("branch-preview.vercel.app", 443),
            "headers": [(b"origin", b"https://attacker.example")],
        }
    )

    with pytest.raises(HTTPException) as exc_info:
        _validate_origin(request, SETTINGS)

    assert exc_info.value.status_code == 403


def test_web_setup_form_builds_dynamic_run_configuration() -> None:
    form = (
        b"shared_categories=health%2C+career&"
        b"category_rules=health+%3D+gym%2C+doctor%0Acareer+%3D+meeting&"
        b"timezone=Europe%2FLondon&fragmented_day_event_threshold=12&"
        b"calendar_ids=primary&calendar_ids=team%40example.com"
    )

    config = _hosted_config_from_form(form)

    assert config == {
        "shared_categories": ["health", "career"],
        "category_rules": {
            "health": ["gym", "doctor"],
            "career": ["meeting"],
        },
        "timezone": "Europe/London",
        "fragmented_day_event_threshold": 12,
        "calendar_ids": ["primary", "team@example.com"],
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"shared_categories": []},
        {"shared_categories": ["health", "health"]},
        {"category_rules": {"unknown": ["keyword"]}},
        {"timezone": "Not/A-Timezone"},
        {"fragmented_day_event_threshold": 0},
    ],
)
def test_web_setup_rejects_invalid_dynamic_configuration(
    changes: dict[str, object],
) -> None:
    valid = {
        "shared_categories": ["health"],
        "category_rules": {"health": ["gym"]},
        "timezone": "Australia/Sydney",
        "fragmented_day_event_threshold": 8,
    }
    valid.update(changes)

    with pytest.raises(HTTPException) as exc_info:
        _validate_hosted_config(valid)

    assert exc_info.value.status_code == 422


def test_web_calendar_fetch_logs_error_type_without_sensitive_content(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def fail_fetch(*_args: object) -> None:
        raise RuntimeError("private calendar payload")

    monkeypatch.setattr(web, "fetch_events_with_credentials", fail_fetch)

    with pytest.raises(HTTPException) as exc_info:
        _events(
            Mock(),
            {
                "timezone": "Australia/Sydney",
                "date_from": "2026-01-01",
                "date_to": "2026-12-31",
            },
        )

    assert exc_info.value.status_code == 502
    assert "RuntimeError" in caplog.text
    assert "private calendar payload" not in caplog.text


def test_web_default_config_removes_friends_category() -> None:
    config = _load_config_for_year(2026)

    assert "friends" not in config["shared_categories"]
    assert "friends" not in config["category_rules"]
    assert "travel" in config["shared_categories"]
    assert config["category_rules"]["travel"] == ["flight", "cruise", "airport"]


def test_web_hosted_config_always_uses_you_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        web,
        "load_config",
        lambda _path: {
            "shared_categories": ["health"],
            "category_rules": {},
            "timezone": "Australia/Sydney",
            "friend": "custom-default",
            "fragmented_day_event_threshold": 8,
        },
    )

    config = _load_config_for_year(2026)

    assert config["friend"] == "you"


def test_web_signed_in_home_exposes_dynamic_setup_and_request_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(web, "_settings", lambda: SETTINGS)
    credentials = Mock()
    monkeypatch.setattr(
        web,
        "_session",
        lambda _request, _settings: ("first@example.com", credentials),
    )
    monkeypatch.setattr(web, "_refresh_credentials", lambda _credentials: None)
    monkeypatch.setattr(
        web,
        "list_calendars_with_credentials",
        lambda _credentials: [
            {"id": "primary", "summary": "Personal", "primary": True},
            {"id": "team@example.com", "summary": "Team"},
        ],
    )
    monkeypatch.setattr(web, "_set_session_cookie", lambda *_args: None)

    response = web.home(Request({"type": "http", "headers": []}))

    assert response.status_code == 200
    body = response.body.decode("utf-8")
    assert 'action="/triage" method="post"' in body
    assert 'name="shared_categories"' in body
    assert 'name="category_rules"' in body
    assert 'name="calendar_ids"' in body
    assert "Personal" in body
    assert "Team" in body
    assert "<h1>Shape your analysis.</h1>" in body
    assert "Shape your<br>analysis." not in body
    assert "white-space: nowrap" in body
    assert "<details><summary>Advanced Configuration</summary>" in body
    assert 'name="friend"' not in body
    assert body.count("<small>") >= 4
    assert 'aria-live="polite"' in body
    assert response.headers["cache-control"] == "no-store"


def test_web_middleware_adds_private_request_id_headers() -> None:
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [],
            "scheme": "https",
            "server": ("calendar.example", 443),
        }
    )

    async def call_next(_request: Request) -> HTMLResponse:
        return HTMLResponse("ok")

    response = asyncio.run(web.add_security_headers(request, call_next))

    assert response.headers["x-request-id"]
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-frame-options"] == "DENY"
    assert (
        "form-action 'self' https://accounts.google.com"
        in response.headers["content-security-policy"]
    )


def test_web_middleware_logs_failed_request_context(
    caplog: pytest.LogCaptureFixture,
) -> None:
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/complete",
            "headers": [],
            "scheme": "https",
            "server": ("calendar.example", 443),
        }
    )

    async def call_next(_request: Request) -> HTMLResponse:
        return HTMLResponse("retry", status_code=502)

    response = asyncio.run(web.add_security_headers(request, call_next))

    assert response.headers["x-request-id"] in caplog.text
    assert "path=/complete" in caplog.text
    assert "status=502" in caplog.text
