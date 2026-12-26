"""Command-line interface."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .analytics import build_summary
from .categorize import load_config, load_overrides
from .importers import import_events
from .models import CalendarEvent
from .render import render_png, write_summary


def _event_dicts_to_models(items: list[dict[str, object]]) -> list[CalendarEvent]:
    return [CalendarEvent.from_google(item) for item in items]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gcal-analyser", description="Local-first calendar analytics")
    subparsers = parser.add_subparsers(dest="command", required=True)

    analyse_parser = subparsers.add_parser(
        "analyse",
        aliases=["analyze"],
        help="Import or fetch calendar events, analyse them, and render a Wrapped report",
    )
    source = analyse_parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", type=Path, metavar="FILE", help="Read local .ics or Google-shaped .json")
    source.add_argument("--google", action="store_true", help="Fetch from Google Calendar using OAuth")
    analyse_parser.add_argument("--credentials", type=Path, default=Path("credentials.json"))
    analyse_parser.add_argument("--token", type=Path, default=Path("token.json"))
    analyse_parser.add_argument("--time-min", help="Google API lower bound (RFC3339)")
    analyse_parser.add_argument("--time-max", help="Google API upper bound (RFC3339, exclusive)")
    analyse_parser.add_argument("--config", type=Path, default=Path("config.toml"))
    analyse_parser.add_argument("--overrides", type=Path, default=Path("categories.csv"))
    analyse_parser.add_argument("--output-dir", type=Path, default=Path("output"))
    analyse_parser.add_argument("--year", type=int, help="analyse one calendar year, e.g. 2025")
    analyse_parser.add_argument("--date-from", help="Inclusive local start date (YYYY-MM-DD)")
    analyse_parser.add_argument("--date-to", help="Inclusive local end date (YYYY-MM-DD)")
    analyse_parser.add_argument("--timezone", help="IANA timezone name; overrides config.toml")

    png_parser = subparsers.add_parser("render-png", help="Render an existing HTML report to PNG (optional extra)")
    png_parser.add_argument("--html", type=Path, default=Path("output/wrapped.html"))
    png_parser.add_argument("--output", type=Path, default=Path("output/wrapped.png"))

    return parser


def _google_time_bounds(args: argparse.Namespace, config: dict[str, object]) -> tuple[str | None, str | None]:
    if args.time_min or args.time_max:
        if not args.time_min or not args.time_max:
            raise ValueError("--time-min and --time-max must be supplied together")
        if args.year is not None or args.date_from or args.date_to:
            raise ValueError("Use either --time-min/--time-max or --year/--date-from/--date-to, not both")
        return args.time_min, args.time_max

    date_from = config.get("date_from")
    date_to = config.get("date_to")
    if not date_from and not date_to:
        raise ValueError("Google input requires a date range (--year/--date-from/--date-to) or explicit API time bounds")
    try:
        zone = ZoneInfo(str(config.get("timezone", "Australia/Sydney")))
        start = date.fromisoformat(str(date_from)) if date_from else None
        end = date.fromisoformat(str(date_to)) if date_to else None
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ValueError(f"Invalid Google date range or IANA timezone: {exc}") from exc
    if start and end and start > end:
        raise ValueError("date-from must be on or before date-to")

    time_min = datetime.combine(start, time.min, tzinfo=zone).isoformat() if start else None
    if end:
        try:
            exclusive_end = end + timedelta(days=1)
        except OverflowError as exc:
            raise ValueError("date-to must be before 9999-12-31") from exc
        time_max = datetime.combine(exclusive_end, time.min, tzinfo=zone).isoformat()
    else:
        time_max = None
    return time_min, time_max


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command in ("analyse", "analyze"):
            config = load_config(args.config)
            if args.timezone:
                config["timezone"] = args.timezone
            if args.year is not None:
                if args.date_from or args.date_to:
                    raise ValueError("--year cannot be combined with --date-from or --date-to")
                if not 1 <= args.year <= 9998:
                    raise ValueError("--year must be between 1 and 9998")
                config["date_from"] = f"{args.year:04d}-01-01"
                config["date_to"] = f"{args.year:04d}-12-31"
            else:
                if args.date_from:
                    config["date_from"] = args.date_from
                if args.date_to:
                    config["date_to"] = args.date_to
            try:
                ZoneInfo(str(config.get("timezone", "Australia/Sydney")))
            except ZoneInfoNotFoundError as exc:
                raise ValueError(f"Unknown IANA timezone: {config.get('timezone')}") from exc

            if args.input:
                if args.time_min or args.time_max:
                    raise ValueError("--time-min/--time-max can only be used with --google")
                events = import_events(args.input)
                source_label = f"Imported {len(events)} events from {args.input}"
            else:
                from .google_calendar import fetch_events

                time_min, time_max = _google_time_bounds(args, config)
                items = fetch_events(args.credentials, args.token, time_min, time_max)
                events = _event_dicts_to_models(items)
                source_label = f"Fetched {len(events)} expanded events from Google Calendar"
            categories = set(config["shared_categories"])
            overrides = load_overrides(args.overrides, categories)
            summary = build_summary(events, config, overrides)
            summary_path, html_path = write_summary(summary, args.output_dir)
            print(
                json.dumps(
                    {
                        "source": source_label,
                        "event_count": summary["event_count"],
                        "timezone": summary["timezone"],
                        "summary": str(summary_path),
                        "html": str(html_path),
                    },
                    indent=2,
                )
            )
            return 0
        if args.command == "render-png":
            output = render_png(args.html, args.output)
            print(f"Rendered {output}")
            return 0
    except (FileNotFoundError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
