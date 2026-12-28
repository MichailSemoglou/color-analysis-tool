"""Fixed-offset color harmony candidates in OkLCh and the legacy HSV space."""

import colorsys

from ..color_spaces import core as color_spaces
from ..color_spaces.converter import _validate_rgb
from ..color_spaces.core import RGB

HARMONY_ENGINE_LABELS = {
    "oklch": "fixed-offset OkLCh hue rotation",
    "hsv_legacy": "v1 HSV hue rotation",
}


class ColorHarmony:
    """Fixed-offset color harmony candidates for a base color."""

    VALID_ENGINES = {"oklch", "hsv_legacy"}

    @staticmethod
    def find_harmonies(base_color: RGB, engine: str = "oklch") -> dict[str, list[RGB]]:
        """Return fixed-offset harmony candidates for a base color.

        Applies complementary, analogous, triadic, and tetradic hue offsets
        in OkLCh or the legacy HSV space. Candidates are starting points, not
        perceptual harmony guarantees.

        Args:
            base_color: RGB tuple of (red, green, blue) values (0-255)
            engine: Harmony engine. 'oklch' (default) applies fixed hue
                offsets in OkLCh and maps results into the sRGB gamut with
                the CSS Color 4 algorithm. 'hsv_legacy' reproduces the v1
                HSV hue rotation.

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
    def _find_harmonies_oklch(base_color: RGB) -> dict[str, list[RGB]]:
        """Fixed-offset OkLCh hue rotation with CSS Color 4 gamut mapping."""
        lightness, chroma, hue = color_spaces.rgb_to_oklch(base_color)

        hue_sets: dict[str, list[float]] = {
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
    def _find_harmonies_hsv(base_color: RGB) -> dict[str, list[RGB]]:
        """v1 HSV hue rotation, retained for reproducibility."""
        r, g, b = base_color
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        h = h * 360

        hsv_sets: dict[str, list[tuple[float, float, float]]] = {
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
