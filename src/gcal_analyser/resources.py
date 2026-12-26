"""Access package resources from source, wheels, and frozen executables."""

from importlib.resources import files


def package_text(name: str) -> str:
    """Read a UTF-8 text resource from the installed package."""
    return files("gcal_analyser").joinpath(name).read_text(encoding="utf-8")
