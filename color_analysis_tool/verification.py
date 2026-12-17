"""On-demand verification against published reference data.

Reruns the numerical reference checks used by the test suite against the
installed implementation, reports pass counts, and names the source version
behind each check.

References:
    CIEDE2000: Sharma, Wu, and Dalal (2005), "The CIEDE2000 color-difference
        formula", Color Research & Application 30(1), 21-30, Table 1,
        https://doi.org/10.1002/col.20070
    OKLab: Ottosson (2020, December 23), "A perceptual color space for image
        processing", matrices revised 2021-01-25,
        https://bottosson.github.io/posts/oklab/
    WCAG: WCAG 2.2 (W3C Recommendation), "relative luminance" definition,
        https://www.w3.org/TR/WCAG22/
    APCA: APCA-W3 algorithm version 0.0.98G-4g (February 15, 2021),
        https://github.com/Myndex/apca-w3
"""

import math
from dataclasses import dataclass
from typing import List, Sequence, Tuple

from .accessibility import apca_contrast, wcag_contrast
from .color_spaces.core import (
    LAB,
    RGB,
    delta_e_ciede2000,
    relative_luminance,
    rgb_to_oklab,
)

CIEDE2000_SOURCE = "Sharma, Wu, and Dalal (2005), Table 1, https://doi.org/10.1002/col.20070"
OKLAB_SOURCE = (
    "Ottosson (2020, December 23), matrices revised 2021-01-25, "
    "https://bottosson.github.io/posts/oklab/"
)
WCAG_SOURCE = "WCAG 2.2 (W3C Recommendation), https://www.w3.org/TR/WCAG22/"
APCA_SOURCE = "APCA-W3 0.0.98G-4g (February 15, 2021), https://github.com/Myndex/apca-w3"

# Sharma, Wu, and Dalal (2005), Table 1: (lab1, lab2, expected CIEDE2000).
SHARMA_CIEDE2000_PAIRS: Tuple[Tuple[LAB, LAB, float], ...] = (
    ((50.0000, 2.6772, -79.7751), (50.0000, 0.0000, -82.7485), 2.0425),
    ((50.0000, 3.1571, -77.2803), (50.0000, 0.0000, -82.7485), 2.8615),
    ((50.0000, 2.8361, -74.0200), (50.0000, 0.0000, -82.7485), 3.4412),
    ((50.0000, -1.3802, -84.2814), (50.0000, 0.0000, -82.7485), 1.0000),
    ((50.0000, -1.1848, -84.8006), (50.0000, 0.0000, -82.7485), 1.0000),
    ((50.0000, -0.9009, -85.5211), (50.0000, 0.0000, -82.7485), 1.0000),
    ((50.0000, 0.0000, 0.0000), (50.0000, -1.0000, 2.0000), 2.3669),
    ((50.0000, -1.0000, 2.0000), (50.0000, 0.0000, 0.0000), 2.3669),
    ((50.0000, 2.4900, -0.0010), (50.0000, -2.4900, 0.0009), 7.1792),
    ((50.0000, 2.4900, -0.0010), (50.0000, -2.4900, 0.0010), 7.1792),
    ((50.0000, 2.4900, -0.0010), (50.0000, -2.4900, 0.0011), 7.2195),
    ((50.0000, 2.4900, -0.0010), (50.0000, -2.4900, 0.0012), 7.2195),
    ((50.0000, -0.0010, 2.4900), (50.0000, 0.0009, -2.4900), 4.8045),
    ((50.0000, -0.0010, 2.4900), (50.0000, 0.0010, -2.4900), 4.8045),
    ((50.0000, -0.0010, 2.4900), (50.0000, 0.0011, -2.4900), 4.7461),
    ((50.0000, 2.5000, 0.0000), (50.0000, 0.0000, -2.5000), 4.3065),
    ((50.0000, 2.5000, 0.0000), (73.0000, 25.0000, -18.0000), 27.1492),
    ((50.0000, 2.5000, 0.0000), (61.0000, -5.0000, 29.0000), 22.8977),
    ((50.0000, 2.5000, 0.0000), (56.0000, -27.0000, -3.0000), 31.9030),
    ((50.0000, 2.5000, 0.0000), (58.0000, 24.0000, 15.0000), 19.4535),
    ((50.0000, 2.5000, 0.0000), (50.0000, 3.1736, 0.5854), 1.0000),
    ((50.0000, 2.5000, 0.0000), (50.0000, 3.2972, 0.0000), 1.0000),
    ((50.0000, 2.5000, 0.0000), (50.0000, 1.8634, 0.5757), 1.0000),
    ((50.0000, 2.5000, 0.0000), (50.0000, 3.2592, 0.3350), 1.0000),
    ((60.2574, -34.0099, 36.2677), (60.4626, -34.1751, 39.4387), 1.2644),
    ((63.0109, -31.0961, -5.8663), (62.8187, -29.7946, -4.0864), 1.2630),
    ((61.2901, 3.7196, -5.3901), (61.4292, 2.2480, -4.9620), 1.8731),
    ((35.0831, -44.1164, 3.7933), (35.0232, -40.0716, 1.5901), 1.8645),
    ((22.7233, 20.0904, -46.6940), (23.0331, 14.9730, -42.5619), 2.0373),
    ((36.4612, 47.8580, 18.3852), (36.2715, 50.5065, 21.2231), 1.4146),
    ((90.8027, -2.0831, 1.4410), (91.1528, -1.6435, 0.0447), 1.4441),
    ((90.9257, -0.5406, -0.9208), (88.6381, -0.8985, -0.7239), 1.5381),
    ((6.7747, -0.2908, -2.4247), (5.8714, -0.0985, -2.2286), 0.6377),
    ((2.0776, 0.0795, -1.1350), (0.9033, -0.0636, -0.5514), 0.9082),
)
SHARMA_TOLERANCE = 1e-4

# Ottosson (2020; matrices revised 2021-01-25): (name, rgb, expected OKLab,
# per-component tolerances).
OTOSSON_OKLAB_REFERENCES: Tuple[
    Tuple[str, RGB, Tuple[float, float, float], Tuple[float, float, float]], ...
] = (
    ("red", (255, 0, 0), (0.6279553606, 0.2248630611, 0.1258462985), (1e-6, 1e-6, 1e-6)),
    ("green", (0, 255, 0), (0.8664396116, -0.2338875742, 0.1794984799), (1e-6, 1e-6, 1e-6)),
    (
        "blue",
        (0, 0, 255),
        (0.4520137184, -0.0324569842, -0.3115281477),
        (1e-6, 1e-6, 1e-6),
    ),
    ("white", (255, 255, 255), (1.0, 0.0, 0.0), (1e-6, 1e-6, 1e-6)),
    ("black", (0, 0, 0), (0.0, 0.0, 0.0), (1e-12, 1e-12, 1e-12)),
)

# WCAG 2.2 relative luminance definition: (name, rgb, expected, tolerance).
WCAG_LUMINANCE_REFERENCES: Tuple[Tuple[str, RGB, float, float], ...] = (
    ("white", (255, 255, 255), 1.0, 1e-12),
    ("black", (0, 0, 0), 0.0, 1e-12),
    ("mid gray", (128, 128, 128), ((128 / 255 + 0.055) / 1.055) ** 2.4, 1e-12),
)

# WCAG 2.2 contrast ratio: (name, rgb1, rgb2, expected, tolerance).
WCAG_CONTRAST_REFERENCES: Tuple[Tuple[str, RGB, RGB, float, float], ...] = (
    ("black on white", (0, 0, 0), (255, 255, 255), 21.0, 1e-9),
    ("identical gray", (128, 128, 128), (128, 128, 128), 1.0, 1e-12),
    ("#777777 on white", (119, 119, 119), (255, 255, 255), 4.48, 0.01),
)

# APCA-W3 0.0.98G-4g: (name, text rgb, background rgb, expected Lc, tolerance).
APCA_REFERENCE_CASES: Tuple[Tuple[str, RGB, RGB, float, float], ...] = (
    ("black on white", (0, 0, 0), (255, 255, 255), 106.0, 1.0),
    ("white on black", (255, 255, 255), (0, 0, 0), -107.9, 1.0),
    ("identical gray", (128, 128, 128), (128, 128, 128), 0.0, 0.0),
    ("near-identical gray", (200, 200, 200), (201, 200, 200), 0.0, 0.0),
)


@dataclass(frozen=True)
class SourceVerification:
    """Outcome of the reference checks for one published source.

    Attributes:
        method: Name of the verified method or check group
        source: Published source and version used for the reference data
        total: Number of reference cases checked
        failures: Description of each failed case, empty when all pass
    """

    method: str
    source: str
    total: int
    failures: Tuple[str, ...]

    @property
    def passed(self) -> int:
        """Number of reference cases that passed."""
        return self.total - len(self.failures)

    @property
    def ok(self) -> bool:
        """True when every reference case passed."""
        return not self.failures


def _check_ciede2000() -> List[str]:
    """Return failure descriptions for the Sharma CIEDE2000 test pairs."""
    failures: List[str] = []
    for index, (lab1, lab2, expected) in enumerate(SHARMA_CIEDE2000_PAIRS, start=1):
        actual = delta_e_ciede2000(lab1, lab2)
        if not math.isfinite(actual) or abs(actual - expected) > SHARMA_TOLERANCE:
            failures.append(f"pair {index}: expected {expected}, got {actual:.4f}")
    return failures


def _check_oklab() -> List[str]:
    """Return failure descriptions for the Ottosson OKLab reference colors."""
    failures: List[str] = []
    for name, rgb, expected, tolerances in OTOSSON_OKLAB_REFERENCES:
        actual = rgb_to_oklab(rgb)
        if any(
            not math.isfinite(got) or abs(got - want) > tolerance
            for got, want, tolerance in zip(actual, expected, tolerances)
        ):
            failures.append(f"{name}: expected {expected}, got {actual}")
    return failures


def _check_wcag() -> List[str]:
    """Return failure descriptions for the WCAG 2.2 reference cases."""
    failures: List[str] = []
    for name, rgb, expected, tolerance in WCAG_LUMINANCE_REFERENCES:
        actual = relative_luminance(rgb)
        if not math.isfinite(actual) or abs(actual - expected) > tolerance:
            failures.append(f"relative luminance of {name}: expected {expected}, got {actual}")
    for name, rgb1, rgb2, expected, tolerance in WCAG_CONTRAST_REFERENCES:
        actual = wcag_contrast(rgb1, rgb2)
        if not math.isfinite(actual) or abs(actual - expected) > tolerance:
            failures.append(f"contrast of {name}: expected {expected}, got {actual}")
    return failures


def _check_apca() -> List[str]:
    """Return failure descriptions for the APCA-W3 reference cases."""
    failures: List[str] = []
    for name, text, background, expected, tolerance in APCA_REFERENCE_CASES:
        actual = apca_contrast(text, background)
        if not math.isfinite(actual) or abs(actual - expected) > tolerance:
            failures.append(f"APCA Lc of {name}: expected {expected}, got {actual}")
    return failures


def verify_sources() -> Tuple[SourceVerification, ...]:
    """Run the published reference checks against the installed implementation.

    Returns:
        One SourceVerification per published source: CIEDE2000, OKLab,
        WCAG 2.2, and APCA-W3. Each entry carries the source version used,
        the case count, and any failed cases.
    """
    return (
        SourceVerification(
            method="CIEDE2000 pairs",
            source=CIEDE2000_SOURCE,
            total=len(SHARMA_CIEDE2000_PAIRS),
            failures=tuple(_check_ciede2000()),
        ),
        SourceVerification(
            method="OKLab reference colors",
            source=OKLAB_SOURCE,
            total=len(OTOSSON_OKLAB_REFERENCES),
            failures=tuple(_check_oklab()),
        ),
        SourceVerification(
            method="WCAG relative luminance and contrast",
            source=WCAG_SOURCE,
            total=len(WCAG_LUMINANCE_REFERENCES) + len(WCAG_CONTRAST_REFERENCES),
            failures=tuple(_check_wcag()),
        ),
        SourceVerification(
            method="APCA contrast",
            source=APCA_SOURCE,
            total=len(APCA_REFERENCE_CASES),
            failures=tuple(_check_apca()),
        ),
    )


def format_verification_report(results: Sequence[SourceVerification]) -> str:
    """Format source verification results as a plain-text report.

    Args:
        results: Results returned by verify_sources()

    Returns:
        Report naming each source version used, the pass count, and any
        failed cases
    """
    lines = ["Source verification", ""]
    for result in results:
        lines.append(f"{result.method}: {result.passed}/{result.total} passed")
        lines.append(f"  Source: {result.source}")
        for failure in result.failures:
            lines.append(f"  FAIL {failure}")
    lines.append("")
    if not results:
        lines.append("No reference checks were run.")
    elif all(result.ok for result in results):
        lines.append("All reference checks passed.")
    else:
        lines.append("Reference verification failed.")
    return "\n".join(lines)
