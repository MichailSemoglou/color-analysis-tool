"""Shared test configuration."""

import random

import pytest
from PIL import Image

from color_analysis_tool.analyzer import ImageAnalyzer


@pytest.fixture(autouse=True)
def seed_random_generators():
    """Seed Python and NumPy global generators before each test."""
    random.seed(0)
    try:
        import numpy as np
    except ImportError:
        pass
    else:
        np.random.seed(0)


@pytest.fixture
def red_image(tmp_path):
    """A 10x10 solid red PNG."""
    img = Image.new("RGB", (10, 10), color=(255, 0, 0))
    path = tmp_path / "red.png"
    img.save(path)
    return path


@pytest.fixture
def two_color_image(tmp_path):
    """A 10x10 image that is half red (top 5 rows) half blue (bottom 5 rows)."""
    img = Image.new("RGB", (10, 10), color=(255, 0, 0))
    for y in range(5, 10):
        for x in range(10):
            img.putpixel((x, y), (0, 0, 255))
    path = tmp_path / "two_color.png"
    img.save(path)
    return path


@pytest.fixture
def analyzer():
    return ImageAnalyzer()


@pytest.fixture
def mixed_alpha_image(tmp_path):
    """A 10x10 RGBA image: 60 fully transparent pixels, 40 opaque red pixels."""
    img = Image.new("RGBA", (10, 10), color=(0, 0, 0, 0))
    for y in range(6, 10):
        for x in range(10):
            img.putpixel((x, y), (255, 0, 0, 255))
    path = tmp_path / "mixed_alpha.png"
    img.save(path)
    return path


@pytest.fixture
def fully_transparent_image(tmp_path):
    """A 10x10 RGBA image in which every pixel is fully transparent."""
    img = Image.new("RGBA", (10, 10), color=(0, 0, 0, 0))
    path = tmp_path / "transparent.png"
    img.save(path)
    return path


@pytest.fixture
def high_color_image(tmp_path):
    """A 32x32 RGB image with 1024 unique colors (above the auto threshold)."""
    img = Image.new("RGB", (32, 32))
    for i in range(1024):
        img.putpixel((i % 32, i // 32), (i % 256, i // 256, (i * 7) % 256))
    path = tmp_path / "high_color.png"
    img.save(path)
    return path
