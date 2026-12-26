"""Vercel entrypoint for the private calendar analysis application."""

from gcal_analyser.web import app

__all__ = ["app"]
