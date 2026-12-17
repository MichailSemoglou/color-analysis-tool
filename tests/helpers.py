"""Shared helpers for the test suite."""

import hashlib
from importlib import resources

from PIL import ImageCms


def srgb_profile_bytes() -> bytes:
    """Return an sRGB ICC profile for color-managed ingestion tests."""
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def sha256_bytes(data: bytes) -> str:
    """Return the lowercase SHA-256 hex digest of bytes."""
    return hashlib.sha256(data).hexdigest()


def bundled_profile_bytes() -> bytes:
    """Return the bytes of the bundled FOGRA39 ICC profile."""
    return (
        resources.files("color_analysis_tool")
        .joinpath("profiles")
        .joinpath("ISOcoated_v2_eci.icc")
        .read_bytes()
    )


def bundled_profile_digest() -> str:
    """Return the SHA-256 digest of the bundled FOGRA39 profile."""
    return sha256_bytes(bundled_profile_bytes())


def bundled_profile_path() -> str:
    """Absolute path to the bundled FOGRA39 ICC profile.

    Resolving through importlib.resources keeps tests independent of the
    working directory pytest runs from.
    """
    return str(
        resources.files("color_analysis_tool").joinpath("profiles").joinpath("ISOcoated_v2_eci.icc")
    )
