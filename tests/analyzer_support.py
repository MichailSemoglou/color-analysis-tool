"""Shared helpers for analyzer and batch tests."""

import json
from importlib import resources
from pathlib import Path

import jsonschema
import pytest
from PIL import Image

from color_analysis_tool.analyzer import ColorConverter, ColorInfo, ImageInfo


def _symlink_or_skip(link, target, *, target_is_directory=False):
    """Create a symlink or skip where the platform refuses it."""
    try:
        link.symlink_to(target, target_is_directory=target_is_directory)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlinks unavailable: {exc}")


def _validated_manifest(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    schema = json.loads(
        resources.files("color_analysis_tool")
        .joinpath("schemas/batch-manifest-v1.json")
        .read_text(encoding="utf-8")
    )
    jsonschema.validate(data, schema)
    return data


def _make_two_color_image(path, top, bottom, size=10):
    """Build an image: top half `top` color, bottom half `bottom` color."""
    img = Image.new("RGB", (size, size), color=top)
    for y in range(size // 2, size):
        for x in range(size):
            img.putpixel((x, y), bottom)
    img.save(path)
    return path


def _multi_color_info(n, filename="multi.png"):
    """Build a synthetic ImageInfo with n distinct colors."""
    # Encode the index across all three channels so every component
    # stays within 0-255 even for n above 256
    rgbs = [(i % 256, (i // 256) % 256, (i // 65536) % 256) for i in range(n)]
    cmyk_values = ColorConverter.rgb_to_cmyk_batch(rgbs)
    colors = [
        ColorInfo(
            rgb=rgb,
            hex=ColorConverter.rgb_to_hex(rgb),
            cmyk=cmyk,
            weight=round(100 / n, 2),
            oklch=ColorConverter.rgb_to_oklch(rgb),
            harmonies={},
        )
        for rgb, cmyk in zip(rgbs, cmyk_values)
    ]
    return ImageInfo(
        filename=filename,
        dimensions=(10, 10),
        format="PNG",
        colors=colors,
        dominant_color=(0, 0, 0),
    )
