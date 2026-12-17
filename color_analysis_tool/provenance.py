"""Provenance records shared by analysis outputs.

Records capture which color profiles and pipeline settings produced an
analysis so JSON documents, design-token metadata, and DataFrame exports
can be compared and reproduced.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional


@dataclass(frozen=True)
class ProfileRecord:
    """Provenance record for an ICC profile or profile-free conversion.

    Attributes:
        display_name: Human-readable profile or method label.
        source: How the profile was selected: 'embedded', 'explicit', or
            'assumed'.
        sha256: SHA-256 hex digest of the profile bytes when a profile file
            backs the conversion, including the bundled FOGRA39 profile;
            None for the assumed sRGB working space and formula-only
            conversions.
    """

    display_name: str
    source: str
    sha256: Optional[str] = None

    def __post_init__(self) -> None:
        """Reject unknown profile sources and malformed SHA-256 digests.

        Raises:
            ValueError: If source is not 'embedded', 'explicit', or
                'assumed', or if sha256 is not a lowercase 64-character
                hex digest.
        """
        if self.source not in {"assumed", "embedded", "explicit"}:
            raise ValueError(
                f"source must be 'assumed', 'embedded', or 'explicit', got {self.source!r}"
            )
        if self.sha256 is not None and re.fullmatch(r"[0-9a-f]{64}", self.sha256) is None:
            raise ValueError("sha256 must be a lowercase 64-character hex digest")

    def to_dict(self) -> Dict[str, object]:
        """Return the record as a JSON-ready dictionary."""
        return {
            "display_name": self.display_name,
            "source": self.source,
            "sha256": self.sha256,
        }


@dataclass(frozen=True)
class TruncationRecord:
    """Output truncation applied by the file exporters.

    Attributes:
        limit: Maximum number of colors written.
        original_count: Number of colors before truncation.
    """

    limit: int
    original_count: int

    def to_dict(self) -> Dict[str, int]:
        """Return the record as a JSON-ready dictionary."""
        return {"limit": self.limit, "original_count": self.original_count}


def clean_profile_name(name: str) -> str:
    """Return a single-line printable profile name for reports.

    Non-printable characters become spaces before whitespace is collapsed,
    so control characters separate words instead of deleting them.
    """
    cleaned = "".join(char if char.isprintable() else " " for char in name)
    return " ".join(cleaned.split()) or "Unnamed ICC profile"


def sha256_hex(data: bytes) -> str:
    """Return the lowercase SHA-256 hex digest of bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    """Return the lowercase SHA-256 hex digest of a file's contents."""
    return hashlib.sha256(path.read_bytes()).hexdigest()
