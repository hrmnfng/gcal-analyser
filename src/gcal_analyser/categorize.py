"""Deterministic title normalization and category assignment."""

from __future__ import annotations

import csv
import os
import re
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gcal_analyser.models import CalendarEvent


@dataclass(frozen=True, slots=True)
class CategoryOverrides:
    """Manual category assignments and event-identity exclusions."""

    categories: dict[str, str]
    excluded_keys: frozenset[str]


def normalize_title(title: str) -> str:
    """Normalize title text for matching during the current analysis run."""
    return " ".join(
        re.sub(r"[^\w]+", " ", title.casefold(), flags=re.UNICODE).split()
    )


def display_category(category: str) -> str:
    """Capitalize a category label for user-facing summaries and controls."""
    return category[:1].upper() + category[1:]


def load_config(path: Path) -> dict[str, Any]:
    """Load the TOML configuration and apply documented defaults."""
    with path.open("rb") as stream:
        config = tomllib.load(stream)
    if not config.get("shared_categories"):
        raise ValueError(
            "Config must define a non-empty shared_categories list"
        )
    config.setdefault("category_rules", {})
    config.setdefault("timezone", "Australia/Sydney")
    config.setdefault("friend", "default")
    config.setdefault("fragmented_day_event_threshold", 8)
    return config


def load_overrides(
    path: Path | None,
    categories: set[str],
) -> CategoryOverrides:
    """Load manual category assignments and exclusions from a CSV file."""
    if path is None or not path.exists():
        return CategoryOverrides(categories={}, excluded_keys=frozenset())
    overrides: dict[str, str] = {}
    excluded_keys: set[str] = set()
    with path.open(newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(
            line for line in stream if not line.lstrip().startswith("#")
        ):
            event_key = row.get("event_key", "").strip()
            title = row.get("title", "").strip()
            category = row.get("category", "").strip()
            exclude_value = row.get("exclude", "").strip().casefold()
            if exclude_value not in {
                "",
                "true",
                "false",
                "1",
                "0",
                "yes",
                "no",
            }:
                raise ValueError(
                    f"Invalid exclude value {exclude_value!r} in categories CSV"
                )
            if not event_key:
                if title and (category or exclude_value):
                    raise ValueError(
                        "Category overrides must use event_key, not title. "
                        "Regenerate this CSV from triage so same-title events "
                        "remain independent."
                    )
                continue
            if category and category not in categories:
                raise ValueError(
                    f"Override category {category!r} is not configured"
                )
            if category:
                overrides[event_key] = category
            if exclude_value in {"true", "1", "yes"}:
                excluded_keys.add(event_key)
            else:
                excluded_keys.discard(event_key)
    return CategoryOverrides(
        categories=overrides,
        excluded_keys=frozenset(excluded_keys),
    )


def assign_category(
    event: CalendarEvent,
    rules: dict[str, list[str]],
    overrides: dict[str, str],
    categories: set[str],
) -> tuple[str | None, str]:
    """Apply an identity-specific override, then deterministic title rules."""
    if event.override_key in overrides:
        return overrides[event.override_key], "override"
    normalized = normalize_title(event.title)
    for category, keywords in rules.items():
        if category not in categories:
            continue
        if any(
            normalize_title(keyword) in normalized
            for keyword in keywords
            if keyword.strip()
        ):
            return category, "rule"
    return None, "uncategorized"


def save_overrides(
    path: Path,
    overrides: CategoryOverrides,
    titles: dict[str, str],
) -> None:
    """Atomically persist identity-keyed category and exclusion decisions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    event_keys = sorted(
        set(overrides.categories) | set(overrides.excluded_keys)
    )
    fd, temporary_name = tempfile.mkstemp(
        prefix=f"{path.stem}-",
        suffix=path.suffix or ".csv",
        dir=path.parent,
        text=True,
    )
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(
                stream,
                fieldnames=["event_key", "title", "category", "exclude"],
            )
            writer.writeheader()
            for event_key in event_keys:
                writer.writerow(
                    {
                        "event_key": event_key,
                        "title": titles.get(event_key, ""),
                        "category": overrides.categories.get(event_key, ""),
                        "exclude": str(
                            event_key in overrides.excluded_keys
                        ).lower(),
                    }
                )
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)
