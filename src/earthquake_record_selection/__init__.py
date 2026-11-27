"""Earthquake Record Selection and Scaling.

Finds earthquake records in ground-motion databases and scales them to a target spectrum.
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("earthquake-record-selection")
except PackageNotFoundError:  # running from a source tree that isn't installed
    __version__ = "0.0.0"
