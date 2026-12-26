"""Security and session tests for the hosted Vercel interface."""

from __future__ import annotations

# Descriptive pytest test names serve as the scenario documentation.
# pylint: disable=missing-function-docstring

import pytest
from fastapi import HTTPException

from gcal_analyser.web import (
    _WEB_SCOPES,
    WebSettings,
    _decrypt,
    _encrypt,
    _is_allowed_email,
)


SETTINGS = WebSettings(
    client_id="client-id",
    client_secret="client-secret",
    session_secret="a-long-test-session-secret-with-32-chars",
    base_url="https://calendar.example.vercel.app",
    allowed_emails=frozenset({"first@example.com", "second@example.com"}),
)


def test_web_oauth_requests_google_email_scope_alias() -> None:
    assert "email" in _WEB_SCOPES
    assert "https://www.googleapis.com/auth/userinfo.email" in _WEB_SCOPES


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
