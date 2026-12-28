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


def _webp_riff_header(chunk, payload):
    """Build a minimal RIFF/WEBP container header for WebP parser tests."""
    body = chunk + len(payload).to_bytes(4, "little") + payload
    return b"RIFF" + (len(body) + 4).to_bytes(4, "little") + b"WEBP" + body


def _webp_vp8_header(width, height, start_code=b"\x9d\x01\x2a"):
    """Build a 30-byte VP8 lossy WebP canvas header for parser tests."""
    payload = (
        b"\x00\x00\x00"
        + start_code
        + (width & 0x3FFF).to_bytes(2, "little")
        + (height & 0x3FFF).to_bytes(2, "little")
    )
    return _webp_riff_header(b"VP8 ", payload)


def _webp_vp8x_header(width, height):
    """Build a 30-byte VP8X extended WebP canvas header for parser tests."""
    payload = (
        b"\x00\x00\x00\x00" + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    )
    return _webp_riff_header(b"VP8X", payload)


def _webp_vp8l_header(width, height, signature=0x2F):
    """Build a 25-byte VP8L lossless WebP canvas header for parser tests."""
    bits = (width - 1) | ((height - 1) << 14)
    payload = bytes([signature]) + bits.to_bytes(4, "little")
    return _webp_riff_header(b"VP8L", payload)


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
