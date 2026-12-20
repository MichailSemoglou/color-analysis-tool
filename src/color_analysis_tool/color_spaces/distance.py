"""Selectable color-distance metrics shared by palette operations.

Provides one conversion-and-distance interface for CIEDE2000 (the default)
and CAM16-UCS. Callers convert each color once and can reuse the
coordinates for pairwise distances.

References:
    CIEDE2000: Sharma, Wu, and Dalal (2005), "The CIEDE2000
        color-difference formula", Color Research & Application 30(1),
        21-30, https://doi.org/10.1002/col.20070
    CAM16-UCS: Li, Li, Wang, Xu, Luo, Cui, Melgosa, Brill, and Pointer
        (2017), "Comprehensive color solutions: CAM16, CAT16, and
        CAM16-UCS", Color Research & Application 42(6), 703-718,
        https://doi.org/10.1002/col.22131
"""

from collections.abc import Callable
from dataclasses import dataclass

from .cam16 import (
    SRGB_VIEWING_CONDITIONS,
    ViewingConditions,
    delta_e_cam16_ucs,
    oklab_to_cam16_ucs,
    rgb_to_cam16_ucs,
)
from .core import (
    RGB,
    OKLab,
    delta_e_ciede2000,
    oklab_to_lab,
    rgb_to_lab,
)

DEFAULT_DISTANCE = "ciede2000"
VALID_DISTANCE_METRICS = ("ciede2000", "cam16_ucs")


@dataclass(frozen=True)
class DistanceMetric:
    """Conversion functions and distance for one color metric.

    Attributes:
        name: Metric identifier from VALID_DISTANCE_METRICS.
        from_rgb: Convert an sRGB tuple (0-255) to metric coordinates.
        from_oklab: Convert an OKLab tuple to metric coordinates without
            clamping or rounding.
        delta: Distance between two coordinate triples in metric units.
    """

    name: str
    from_rgb: Callable[[RGB], tuple[float, float, float]]
    from_oklab: Callable[[OKLab], tuple[float, float, float]]
    delta: Callable[
        [tuple[float, float, float], tuple[float, float, float]],
        float,
    ]


def get_distance_metric(
    distance: str = DEFAULT_DISTANCE,
    conditions: ViewingConditions = SRGB_VIEWING_CONDITIONS,
) -> DistanceMetric:
    """Return the conversion and distance functions for a metric.

    Args:
        distance: Metric identifier, either "ciede2000" or "cam16_ucs".
        conditions: CAM16 viewing conditions; ignored by CIEDE2000.

    Returns:
        DistanceMetric with coordinate conversions and delta function.

    Raises:
        ValueError: If distance is not a supported metric.
    """
    if distance == "ciede2000":
        return DistanceMetric(
            name=distance,
            from_rgb=rgb_to_lab,
            from_oklab=oklab_to_lab,
            delta=delta_e_ciede2000,
        )
    if distance == "cam16_ucs":
        return DistanceMetric(
            name=distance,
            from_rgb=lambda rgb: rgb_to_cam16_ucs(rgb, conditions),
            from_oklab=lambda oklab: oklab_to_cam16_ucs(oklab, conditions),
            delta=delta_e_cam16_ucs,
        )
    raise ValueError(f"distance must be one of {VALID_DISTANCE_METRICS}, got {distance!r}")


def color_distance(
    rgb1: RGB,
    rgb2: RGB,
    distance: str = DEFAULT_DISTANCE,
    conditions: ViewingConditions = SRGB_VIEWING_CONDITIONS,
) -> float:
    """Compute the distance between two sRGB colors.

    Args:
        rgb1: First RGB tuple (0-255).
        rgb2: Second RGB tuple (0-255).
        distance: Metric identifier, "ciede2000" or "cam16_ucs".
        conditions: CAM16 viewing conditions; ignored by CIEDE2000.

    Returns:
        Color difference in the selected metric's native units.

    Raises:
        ValueError: If distance is not a supported metric.
    """
    metric = get_distance_metric(distance, conditions)
    return metric.delta(metric.from_rgb(rgb1), metric.from_rgb(rgb2))
