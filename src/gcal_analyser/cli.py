"""Command-line interface."""

from __future__ import annotations

import argparse
import json
import sys
import webbrowser
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from gcal_analyser.analytics import build_summary
from gcal_analyser.categorize import load_config, load_overrides
from gcal_analyser.google_calendar import fetch_events
from gcal_analyser.importers import import_events
from gcal_analyser.models import CalendarEvent
from gcal_analyser.render import render_png, write_summary
from gcal_analyser.triage import run_interactive_triage


def _runtime_path(name: str, *, bundled_fallback: bool = False) -> Path:
    """Resolve a writable default beside a frozen app or in the current dir."""
    if not getattr(sys, "frozen", False):
        return Path(name)
    executable_path = Path(sys.executable).resolve().parent / name
    if executable_path.exists() or not bundled_fallback:
        return executable_path
    bundle_root = Path(getattr(sys, "_MEIPASS", sys.executable))
    return bundle_root / name


def _default_overrides_path() -> Path:
    """Prefer triaged-categories.csv and support the legacy filename."""
    current = _runtime_path("triaged-categories.csv")
    if current.exists():
        return current
    legacy = _runtime_path("categories.csv")
    return legacy if legacy.exists() else current


def _select_local_calendar() -> Path | None:
    """Ask a desktop user for an ICS or JSON export when the app is opened."""
    try:
        import tkinter as tk  # pylint: disable=import-outside-toplevel
        from tkinter import filedialog  # pylint: disable=import-outside-toplevel
    except ImportError:
        return None
    root = tk.Tk()
    root.withdraw()
    selected = filedialog.askopenfilename(
        title="Choose a calendar export",
        filetypes=[
            ("Calendar files", "*.ics *.json"),
            ("ICS calendar", "*.ics"),
            ("JSON calendar", "*.json"),
        ],
    )
    root.destroy()
    return Path(selected) if selected else None


def _available_analysis_years(input_path: Path, config_path: Path) -> list[int]:
    """Return years represented by a local calendar in the target timezone."""
    config = load_config(config_path)
    zone = ZoneInfo(str(config.get("timezone", "Australia/Sydney")))
    events = import_events(input_path)
    return sorted(
        {
            (
                event.start.year
                if event.all_day
                else event.start.astimezone(zone).year
            )
            for event in events
            if event.status != "cancelled"
        }
    )


def _select_analysis_year(years: list[int]) -> int | None:
    """Prompt a portable-app user to choose one year from the import."""
    if len(years) < 2:
        return years[0] if years else None
    try:
        import tkinter as tk  # pylint: disable=import-outside-toplevel
        from tkinter import simpledialog  # pylint: disable=import-outside-toplevel
    except ImportError:
        return max(years)
    root = tk.Tk()
    root.withdraw()
    selected = simpledialog.askinteger(
        "Choose analysis year",
        "This calendar contains multiple years.\n"
        + "Enter the year to include in the report:\n\n"
        + ", ".join(str(year) for year in years),
        parent=root,
        initialvalue=max(years),
        minvalue=min(years),
        maxvalue=max(years),
    )
    root.destroy()
    return selected


def _portable_arguments(
    argv: list[str] | None,
    selected_input: Path | None = None,
) -> list[str] | None:
    """Map no-argument and dropped-file launches to the analyse command."""
    if argv is not None:
        return argv
    arguments = list(sys.argv[1:])
    if not getattr(sys, "frozen", False):
        return arguments
    if len(arguments) == 1 and Path(arguments[0]).suffix.casefold() in {
        ".ics",
        ".json",
    }:
        return ["analyse", "--input", arguments[0]]
    if arguments:
        return arguments
    selected_input = selected_input or _select_local_calendar()
    if selected_input is None:
        return None
    return ["analyse", "--input", str(selected_input)]


def _event_dicts_to_models(
    items: list[dict[str, object]],
) -> list[CalendarEvent]:
    return [CalendarEvent.from_google(item) for item in items]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gcal-analyser", description="Local-first calendar analytics"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    analyse_parser = subparsers.add_parser(
        "analyse",
        aliases=["analyze"],
        help="Import or fetch events, analyse them, and render a report",
    )
    source = analyse_parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--input",
        type=Path,
        metavar="FILE",
        help="Read local .ics or Google-shaped .json",
    )
    source.add_argument(
        "--google",
        action="store_true",
        help="Fetch from Google Calendar using OAuth",
    )
    analyse_parser.add_argument(
        "--credentials", type=Path, default=_runtime_path("credentials.json")
    )
    analyse_parser.add_argument(
        "--token", type=Path, default=_runtime_path("token.json")
    )
    analyse_parser.add_argument(
        "--time-min", help="Google API lower bound (RFC3339)"
    )
    analyse_parser.add_argument(
        "--time-max", help="Google API upper bound (RFC3339, exclusive)"
    )
    analyse_parser.add_argument(
        "--config",
        type=Path,
        default=_runtime_path("config.toml", bundled_fallback=True),
    )
    analyse_parser.add_argument(
        "--overrides", type=Path, default=_default_overrides_path()
    )
    analyse_parser.add_argument(
        "--output-dir", type=Path, default=_runtime_path("output")
    )
    analyse_parser.add_argument(
        "--year", type=int, help="analyse one calendar year, e.g. 2026"
    )
    analyse_parser.add_argument(
        "--date-from", help="Inclusive local start date (YYYY-MM-DD)"
    )
    analyse_parser.add_argument(
        "--date-to", help="Inclusive local end date (YYYY-MM-DD)"
    )
    analyse_parser.add_argument(
        "--timezone", help="IANA timezone name; overrides config.toml"
    )
    analyse_parser.add_argument(
        "--no-triage",
        dest="triage",
        action="store_false",
        help="Skip generating and opening the private review page",
    )
    analyse_parser.set_defaults(triage=True)

    png_parser = subparsers.add_parser(
        "render-png",
        help="Render an existing HTML report to PNG (optional extra)",
    )
    png_parser.add_argument(
        "--html", type=Path, default=Path("output/wrapped.html")
    )
    png_parser.add_argument(
        "--output", type=Path, default=Path("output/wrapped.png")
    )

    return parser


def _google_time_bounds(
    args: argparse.Namespace, config: dict[str, object]
) -> tuple[str | None, str | None]:
    if args.time_min or args.time_max:
        if not args.time_min or not args.time_max:
            raise ValueError(
                "--time-min and --time-max must be supplied together"
            )
        if args.year is not None or args.date_from or args.date_to:
            raise ValueError("Use API bounds or date/year bounds, not both.")
        return args.time_min, args.time_max

    date_from = config.get("date_from")
    date_to = config.get("date_to")
    if not date_from and not date_to:
        raise ValueError(
            "Google input needs a date range or explicit API bounds."
        )
    try:
        zone = ZoneInfo(str(config.get("timezone", "Australia/Sydney")))
        start = date.fromisoformat(str(date_from)) if date_from else None
        end = date.fromisoformat(str(date_to)) if date_to else None
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ValueError(
            f"Invalid Google date range or IANA timezone: {exc}"
        ) from exc
    if start and end and start > end:
        raise ValueError("date-from must be on or before date-to")

    time_min = (
        datetime.combine(start, time.min, tzinfo=zone).isoformat()
        if start
        else None
    )
    if end:
        try:
            exclusive_end = end + timedelta(days=1)
        except OverflowError as exc:
            raise ValueError("date-to must be before 9999-12-31") from exc
        time_max = datetime.combine(
            exclusive_end, time.min, tzinfo=zone
        ).isoformat()
    else:
        time_max = None
    return time_min, time_max


def _load_analysis_config(args: argparse.Namespace) -> dict[str, Any]:
    """Load configuration and apply date/timezone command-line overrides."""
    config = load_config(args.config)
    if args.timezone:
        config["timezone"] = args.timezone
    if args.year is not None:
        if args.date_from or args.date_to:
            raise ValueError(
                "--year cannot be combined with explicit date bounds"
            )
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
        raise ValueError(
            f"Unknown IANA timezone: {config.get('timezone')}"
        ) from exc
    return config


def _load_event_source(
    args: argparse.Namespace, config: dict[str, Any]
) -> tuple[list[CalendarEvent], str]:
    """Read the selected local file or retrieve events from Google Calendar."""
    if args.input:
        if args.time_min or args.time_max:
            raise ValueError(
                "--time-min/--time-max can only be used with --google"
            )
        events = import_events(args.input)
        return events, f"Imported {len(events)} events from {args.input}"

    time_min, time_max = _google_time_bounds(args, config)
    items = fetch_events(args.credentials, args.token, time_min, time_max)
    events = _event_dicts_to_models(items)
    return events, f"Fetched {len(events)} expanded events from Google Calendar"


def _run_analysis(args: argparse.Namespace) -> int:
    """Run one complete import, analysis, and export workflow."""
    config = _load_analysis_config(args)
    events, source_label = _load_event_source(args, config)
    categories = set(config["shared_categories"]) | {"misc"}
    overrides = load_overrides(args.overrides, categories)
    triage_url = None
    if args.triage:
        overrides, triage_url = run_interactive_triage(
            events, config, overrides, args.overrides
        )
    summary = build_summary(events, config, overrides)
    summary_path, html_path, events_path = write_summary(
        summary, args.output_dir
    )
    webbrowser.open(html_path.resolve().as_uri())
    print(
        json.dumps(
            {
                "source": source_label,
                "event_count": summary["event_count"],
                "timezone": summary["timezone"],
                "summary": str(summary_path),
                "html": str(html_path),
                "events": str(events_path),
                "triage_url": triage_url,
            },
            indent=2,
        )
    )
    return 0


def _needs_portable_year_prompt(
    args: argparse.Namespace, portable_launch: bool
) -> bool:
    """Return whether a frozen local import needs an analysis-year choice."""
    if not portable_launch or args.command not in ("analyse", "analyze"):
        return False
    config = load_config(args.config)
    return all(
        (
            args.input is not None,
            args.year is None,
            not args.date_from,
            not args.date_to,
            not config.get("date_from"),
            not config.get("date_to"),
            not args.time_min,
            not args.time_max,
        )
    )


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments and run the selected local report command."""
    portable_launch = argv is None and bool(getattr(sys, "frozen", False))
    portable_argv = _portable_arguments(argv)
    if portable_argv is None:
        return 0
    args = _parser().parse_args(portable_argv)
    try:
        if args.command in ("analyse", "analyze"):
            if _needs_portable_year_prompt(args, portable_launch):
                selected_year = _select_analysis_year(
                    _available_analysis_years(args.input, args.config)
                )
                if selected_year is None:
                    return 0
                args.year = selected_year
            return _run_analysis(args)
        output = render_png(args.html, args.output)
        print(f"Rendered {output}")
        return 0
    except (
        FileNotFoundError,
        ValueError,
        RuntimeError,
        json.JSONDecodeError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
