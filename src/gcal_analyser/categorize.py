"""Deterministic title normalization and category assignment."""

from __future__ import annotations

import csv
import re
import tomllib
from pathlib import Path
from typing import Any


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


def load_overrides(path: Path | None, categories: set[str]) -> dict[str, str]:
    """Load title-to-category overrides, validating configured categories."""
    if path is None or not path.exists():
        return {}
    overrides: dict[str, str] = {}
    with path.open(newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(
            line for line in stream if not line.lstrip().startswith("#")
        ):
            title = normalize_title(row.get("title", ""))
            category = row.get("category", "").strip()
            if not title or not category:
                continue
            if category not in categories:
                raise ValueError(
                    f"Override category {category!r} is not configured"
                )
            overrides[title] = category
    return overrides


def assign_category(
    title: str,
    rules: dict[str, list[str]],
    overrides: dict[str, str],
    categories: set[str],
) -> tuple[str | None, str]:
    """Choose an explicit override before applying deterministic title rules."""
    normalized = normalize_title(title)
    if normalized in overrides:
        return overrides[normalized], "override"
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
