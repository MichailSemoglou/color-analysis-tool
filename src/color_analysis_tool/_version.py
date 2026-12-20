"""Resolve the package version from installed metadata or project metadata."""

import tomllib
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _distribution_version
from pathlib import Path


def _source_version() -> str:
    """Read the project version from a source checkout."""
    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
    with pyproject.open("rb") as stream:
        return str(tomllib.load(stream)["project"]["version"])


def _get_version() -> str:
    """Return installed metadata or the source project's version."""
    try:
        return _distribution_version("color-analysis-tool")
    except PackageNotFoundError:
        try:
            return _source_version()
        except (KeyError, OSError, tomllib.TOMLDecodeError):
            return "unknown"


__version__ = _get_version()
