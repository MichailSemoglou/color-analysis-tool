"""Provenance records shared by analysis outputs.

Records capture which color profiles and pipeline settings produced an
analysis so JSON documents, design-token metadata, and DataFrame exports
can be compared and reproduced.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

ANALYSIS_LIMITATIONS: tuple[str, ...] = (
    (
        "WCAG verdicts cover normal text only: AA at 4.5:1 or above and AAA at 7.0:1 or above. "
        "Large-text thresholds (AA 3.0:1, AAA 4.5:1) and the non-text threshold (3.0:1) are not "
        "evaluated."
    ),
    (
        "Contrast ratios cover white, black, and the dominant color only. Gradients, background "
        "images, and surrounding context are not evaluated."
    ),
    (
        "Harmony candidates are computed only for the first 50 colors after sorting. Later colors "
        "carry no harmonies."
    ),
    (
        "Unbounded analysis (max_colors=0) enriches at most 4096 colors when an image has more "
        "unique visible colors, keeping the most frequent; weights remain percentages of all "
        "visible pixels. File exports truncate output to 1000 colors when an analysis yields more. "
        "DataFrame exports are not subject to the file-export cap and can contain up to 4096 "
        "colors."
    ),
    (
        "APCA Lc values follow APCA-W3 0.0.98G-4g and are experimental. They are not a WCAG "
        "conformance criterion."
    ),
)

ANALYSIS_ASSUMPTIONS: tuple[str, ...] = (
    (
        "Untagged non-CMYK images are assumed to be sRGB, and untagged CMYK images use the bundled "
        "FOGRA39 profile. Embedded or explicit profiles are converted to sRGB."
    ),
    (
        "Fully transparent pixels are excluded. Pixels with any nonzero alpha count with their "
        "original RGB channels rather than being composited against a background."
    ),
    (
        "Palette weights are percentages of visible pixels. Perceptual extraction uses "
        "deterministic k-means++ clustering in OKLab with CIEDE2000 near-duplicate merging."
    ),
    (
        "Harmony candidates use fixed hue offsets in OkLCh, or the v1 HSV engine when selected. "
        "They are starting points, not perceptual harmony guarantees."
    ),
    ("WCAG ratios assume opaque sRGB colors. The dominant color is not compared against itself."),
)


def analysis_assumptions(
    alpha_policy: str = "visible", background: str | None = None
) -> tuple[str, ...]:
    """Return the stated analysis assumptions for an alpha policy.

    Args:
        alpha_policy: Alpha handling policy, 'visible' or 'composite'.
        background: Normalized #rrggbb background used by 'composite'.

    Returns:
        Assumption strings for the selected policy. The visible policy
        returns the default tuple, and the composite policy replaces the
        alpha assumption with the declared background.
    """
    if alpha_policy != "composite":
        return ANALYSIS_ASSUMPTIONS
    return (
        ANALYSIS_ASSUMPTIONS[0],
        (
            "Fully transparent pixels are excluded. Pixels with any nonzero alpha are "
            f"composited over the declared background {background} before palette weighting "
            "and contrast."
        ),
        *ANALYSIS_ASSUMPTIONS[2:],
    )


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
    sha256: str | None = None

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

    def to_dict(self) -> dict[str, object]:
        """Return the record as a JSON-ready dictionary."""
        return {
            "display_name": self.display_name,
            "source": self.source,
            "sha256": self.sha256,
        }


@dataclass(frozen=True)
class TruncationRecord:
    """Truncation applied by analysis or the file exporters.

    Attributes:
        limit: Maximum number of colors kept or written.
        original_count: Number of colors before truncation.
    """

    limit: int
    original_count: int

    def to_dict(self) -> dict[str, int]:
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
