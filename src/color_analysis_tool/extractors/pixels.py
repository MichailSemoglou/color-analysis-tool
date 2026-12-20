"""Pixel counting and quantization helpers for image palette extraction."""

from collections import Counter
from collections.abc import Iterable
from typing import cast

from PIL import Image

from ..color_spaces.core import RGB

RGBA = tuple[int, int, int, int]


def _count_visible_rgb(image: Image.Image) -> "Counter[RGB]":
    """Count pixels by RGB value, dropping fully transparent pixels.

    Alpha only decides whether a pixel is visible, so semi-transparent
    variants of one color merge into a single count instead of appearing
    as duplicates with split weights.
    """
    # cast: Pillow types get_flattened_data loosely; callers pass RGBA
    # images. Counter consumes the iterable directly, so no full pixel
    # list is ever materialized.
    pixels = cast(Iterable[RGBA], image.get_flattened_data())
    counts: Counter[RGB] = Counter()
    for (r, g, b, a), count in Counter(pixels).items():
        if a > 0:
            counts[(r, g, b)] += count
    return counts


def _unique_visible_exceeds(image: Image.Image, threshold: int) -> bool:
    """Return True when an image has more than threshold unique visible colors.

    Bounded probe for the auto-palette decision in the legacy extractor:
    it stops at threshold + 1 unique colors, so its memory cost does not
    scale with the number of colors in the image. The perceptual extractor
    does not use it; clustering needs the full color counts anyway.
    """
    seen = set()
    for r, g, b, a in cast(Iterable[RGBA], image.get_flattened_data()):
        if a > 0:
            seen.add((r, g, b))
            if len(seen) > threshold:
                return True
    return False


def _quantize_preserving_alpha(image: Image.Image, colors: int) -> Image.Image:
    """Quantize an RGBA image to at most colors colors, preserving alpha.

    Used only by the legacy extractor; the perceptual extractor clusters
    the counted colors instead. MEDIANCUT quantizes RGB only, so the alpha
    channel is reattached afterwards. The RGB payload of fully transparent
    pixels is flattened to a single color first: invisible pixels then
    occupy at most one palette slot instead of shifting palette boundaries.
    """
    rgba = image.convert("RGBA")
    rgb_image = rgba.convert("RGB")
    transparent_mask = rgba.getchannel("A").point(lambda a: 255 if a == 0 else 0)
    rgb_image.paste((0, 0, 0), mask=transparent_mask)
    quantized = rgb_image.quantize(colors=colors, method=Image.Quantize.MEDIANCUT)
    result = quantized.convert("RGB")
    result.putalpha(rgba.getchannel("A"))
    return result
