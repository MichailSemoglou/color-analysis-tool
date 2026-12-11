"""Color harmony calculations in OKLCh and the legacy HSV space."""

import colorsys
from typing import Dict, List, Tuple

from ..color_spaces import core as color_spaces
from ..color_spaces.converter import _validate_rgb
from ..color_spaces.core import RGB


class ColorHarmony:
    """Class for calculating color harmonies."""

    VALID_ENGINES = {"oklch", "hsv_legacy"}

    @staticmethod
    def find_harmonies(base_color: RGB, engine: str = "oklch") -> Dict[str, List[RGB]]:
        """Calculate color harmonies for a given base color.

        Calculates complementary, analogous, triadic, and tetradic
        color harmonies based on color theory principles.

        Args:
            base_color: RGB tuple of (red, green, blue) values (0-255)
            engine: Harmony engine. 'oklch' (default) rotates hue in OKLCh
                and maps results into the sRGB gamut by hue-preserving
                chroma reduction, giving perceptually even hue steps.
                'hsv_legacy' reproduces the v1 HSV hue rotation.

        Returns:
            Dictionary mapping harmony type names to lists of RGB colors

        Raises:
            ValueError: If base_color does not hold three channel values
                in 0-255, or engine is not 'oklch' or 'hsv_legacy'.
        """
        _validate_rgb(base_color, "find_harmonies")
        if engine == "hsv_legacy":
            return ColorHarmony._find_harmonies_hsv(base_color)
        if engine != "oklch":
            raise ValueError(f"engine must be one of {ColorHarmony.VALID_ENGINES}, got {engine!r}")
        return ColorHarmony._find_harmonies_oklch(base_color)

    @staticmethod
    def _find_harmonies_oklch(base_color: RGB) -> Dict[str, List[RGB]]:
        """OKLCh hue rotation with hue-preserving gamut mapping."""
        lightness, chroma, hue = color_spaces.rgb_to_oklch(base_color)

        hue_sets: Dict[str, List[float]] = {
            "complementary": [(hue + 180) % 360],
            "analogous": [(hue - 30) % 360, hue, (hue + 30) % 360],
            "triadic": [(hue + 120) % 360, hue, (hue + 240) % 360],
            "tetradic": [hue, (hue + 90) % 360, (hue + 180) % 360, (hue + 270) % 360],
        }

        return {
            key: [color_spaces.gamut_map_oklch((lightness, chroma, h)) for h in hues]
            for key, hues in hue_sets.items()
        }

    @staticmethod
    def _find_harmonies_hsv(base_color: RGB) -> Dict[str, List[RGB]]:
        """v1 HSV hue rotation, retained for reproducibility."""
        r, g, b = base_color
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        h = h * 360

        hsv_sets: Dict[str, List[Tuple[float, float, float]]] = {
            "complementary": [((h + 180) % 360, s, v)],
            "analogous": [
                ((h - 30) % 360, s, v),
                (h, s, v),
                ((h + 30) % 360, s, v),
            ],
            "triadic": [
                ((h + 120) % 360, s, v),
                (h, s, v),
                ((h + 240) % 360, s, v),
            ],
            "tetradic": [
                (h, s, v),
                ((h + 90) % 360, s, v),
                ((h + 180) % 360, s, v),
                ((h + 270) % 360, s, v),
            ],
        }

        return {
            key: [
                tuple(round(x * 255) for x in colorsys.hsv_to_rgb(hh / 360, ss, vv))  # type: ignore[misc]
                for hh, ss, vv in colors
            ]
            for key, colors in hsv_sets.items()
        }
