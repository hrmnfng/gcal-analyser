"""Validation and form parsing for hosted per-run configuration."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException


def _validate_categories(value: Any) -> list[str]:
    """Validate and normalize the hosted category list."""
    if (
        not isinstance(value, list)
        or not 1 <= len(value) <= 24
        or any(
            not isinstance(category, str)
            or not 1 <= len(category.strip()) <= 48
            or not re.fullmatch(r"[\w .&+/'-]+", category.strip())
            for category in value
        )
    ):
        raise HTTPException(422, "Provide 1–24 valid shared categories.")
    categories = [category.strip() for category in value]
    if len(set(categories)) != len(categories):
        raise HTTPException(422, "Shared categories must be unique.")
    return categories


def _validate_category_rules(
    value: Any,
    categories: list[str],
) -> dict[str, list[str]]:
    """Validate and normalize hosted category keyword rules."""
    if not isinstance(value, dict) or len(value) > len(categories):
        raise HTTPException(422, "Category rules must be an object.")
    if set(value) - set(categories):
        raise HTTPException(422, "A rule refers to an unknown category.")
    normalized: dict[str, list[str]] = {}
    for category, keywords in value.items():
        if (
            not isinstance(keywords, list)
            or len(keywords) > 50
            or any(
                not isinstance(keyword, str)
                or not keyword.strip()
                or len(keyword.strip()) > 80
                for keyword in keywords
            )
        ):
            raise HTTPException(
                422, "Each category may have up to 50 non-empty keywords."
            )
        normalized[category] = [keyword.strip() for keyword in keywords]
    return normalized


def validate_hosted_config(value: Any) -> dict[str, Any]:
    """Validate bounded per-run configuration submitted by a user."""
    if not isinstance(value, dict):
        raise HTTPException(422, "The setup configuration must be an object.")
    allowed = {
        "shared_categories",
        "category_rules",
        "timezone",
        "fragmented_day_event_threshold",
        "calendar_ids",
    }
    if set(value) - allowed:
        raise HTTPException(
            422, "The setup configuration contains unknown fields."
        )

    categories = _validate_categories(value.get("shared_categories"))
    rules = _validate_category_rules(value.get("category_rules"), categories)

    timezone = value.get("timezone")
    if not isinstance(timezone, str) or len(timezone) > 80:
        raise HTTPException(422, "Choose a valid IANA timezone.")
    try:
        ZoneInfo(timezone)
    except ZoneInfoNotFoundError as exc:
        raise HTTPException(422, "Choose a valid IANA timezone.") from exc

    calendar_ids = value.get("calendar_ids", ["primary"])
    if (
        not isinstance(calendar_ids, list)
        or not 1 <= len(calendar_ids) <= 50
        or any(
            not isinstance(calendar_id, str)
            or not 1 <= len(calendar_id.strip()) <= 500
            for calendar_id in calendar_ids
        )
        or len(set(calendar_ids)) != len(calendar_ids)
    ):
        raise HTTPException(422, "Choose between 1 and 50 calendars.")

    threshold = value.get("fragmented_day_event_threshold")
    if not isinstance(threshold, int) or isinstance(threshold, bool):
        raise HTTPException(
            422, "Fragmentation threshold must be a whole number."
        )
    if not 1 <= threshold <= 100:
        raise HTTPException(
            422, "Fragmentation threshold must be between 1 and 100."
        )

    return {
        "shared_categories": categories,
        "category_rules": rules,
        "timezone": timezone,
        "fragmented_day_event_threshold": threshold,
        "calendar_ids": [calendar_id.strip() for calendar_id in calendar_ids],
    }


def hosted_config_from_form(body: bytes) -> dict[str, Any]:
    """Parse the URL-encoded setup form into hosted configuration fields."""
    if len(body) > 32_000:
        raise HTTPException(413, "The setup request is too large.")
    try:
        values = parse_qs(body.decode("utf-8"), keep_blank_values=True)
    except UnicodeDecodeError as exc:
        raise HTTPException(400, "The setup form is not valid UTF-8.") from exc

    categories = [
        category.strip()
        for category in values.get("shared_categories", [""])[0].split(",")
        if category.strip()
    ]
    rules: dict[str, list[str]] = {}
    for line in values.get("category_rules", [""])[0].splitlines():
        if not line.strip():
            continue
        category, separator, keywords_text = line.partition("=")
        category = category.strip()
        if not separator or not category:
            raise HTTPException(
                422, "Each category-rule line must use category = keyword."
            )
        if category in rules:
            raise HTTPException(422, "Each category rule may appear only once.")
        rules[category] = [
            keyword.strip()
            for keyword in keywords_text.split(",")
            if keyword.strip()
        ]
    try:
        threshold = int(values.get("fragmented_day_event_threshold", ["8"])[0])
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            422, "Fragmentation threshold must be a whole number."
        ) from exc
    return validate_hosted_config(
        {
            "shared_categories": categories,
            "category_rules": rules,
            "timezone": values.get("timezone", [""])[0].strip(),
            "fragmented_day_event_threshold": threshold,
            "calendar_ids": values.get("calendar_ids", []),
        }
    )
