"""Scribeo: turn one JSON tutorial script into a narrated video."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("scribeo")
except PackageNotFoundError:  # running from a checkout that was never installed
    __version__ = "0.0.0"
