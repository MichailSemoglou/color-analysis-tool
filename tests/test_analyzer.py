"""Core image analysis tests using synthetic in-memory images."""

import json
import logging
import subprocess
import sys
import warnings

import pytest
from PIL import Image

try:
    import pandas as pd
except ImportError:
    pd = None

from color_analysis_tool import (
    ImageLimitError,
    ProfileRecord,
    TruncationRecord,
)
from color_analysis_tool import analyzer as analyzer_module
from color_analysis_tool.accessibility import contrast_report
from color_analysis_tool.analyzer import (
    _IMAGE_OPEN_LOCK,
    ColorConverter,
    ColorInfo,
    ImageInfo,
    _effective_pixel_limit,
    _image_limit_error,
    _parse_webp_dimensions,
    _PixelLimit,
    _translate_decompression_bomb_error,
)
from color_analysis_tool.color_spaces.converter import cmyk_profile_record
from color_analysis_tool.extractors.pixels import _apply_alpha_policy

from .analyzer_support import (
    _make_two_color_image,
    _webp_riff_header,
    _webp_vp8_header,
    _webp_vp8l_header,
    _webp_vp8x_header,
)
from .helpers import (
    bundled_profile_bytes,
    bundled_profile_digest,
    bundled_profile_path,
    sha256_bytes,
)


class TestAnalyzeImage:
    def test_returns_image_info(self, analyzer, red_image):
        result = analyzer.analyze_image(red_image)
        assert isinstance(result, ImageInfo)

    def test_filename(self, analyzer, red_image):
        result = analyzer.analyze_image(red_image)
        assert result.filename == "red.png"

    def test_dimensions(self, analyzer, red_image):
        result = analyzer.analyze_image(red_image)
        assert result.dimensions == (10, 10)

    def test_dominant_color_solid_red(self, analyzer, red_image):
        result = analyzer.analyze_image(red_image)
        assert result.dominant_color == (255, 0, 0)

    def test_colors_list_not_empty(self, analyzer, red_image):
        result = analyzer.analyze_image(red_image)
        assert len(result.colors) > 0

    def test_color_info_fields(self, analyzer, red_image):
        result = analyzer.analyze_image(red_image)
        color = result.colors[0]
        assert isinstance(color, ColorInfo)
        assert color.rgb == (255, 0, 0)
        assert color.hex == "#ff0000"
        assert color.weight == 100.0

    def test_color_info_perceptual_fields(self, analyzer, red_image):
        result = analyzer.analyze_image(red_image)
        color = result.colors[0]
        assert color.oklch == pytest.approx((0.628, 0.2577, 29.2339), abs=1e-3)
        assert color.contrast is not None
        assert color.contrast.on_white.wcag_ratio == pytest.approx(4.0, abs=0.01)
        # The analyzed color is the dominant color: no self-comparison
        assert color.contrast.vs_dominant is None

    def test_cmyk_is_icc_based_by_default(self, analyzer, red_image):
        result = analyzer.analyze_image(red_image)
        assert result.colors[0].cmyk == ColorConverter.rgb_to_cmyk(255, 0, 0)
        assert result.cmyk_profile == ProfileRecord(
            "FOGRA39 (ISO Coated v2)", "assumed", bundled_profile_digest()
        )

    def test_two_colors_detected(self, analyzer, two_color_image):
        result = analyzer.analyze_image(two_color_image)
        rgbs = [c.rgb for c in result.colors]
        assert (255, 0, 0) in rgbs
        assert (0, 0, 255) in rgbs

    def test_frequencies_sum_to_100(self, analyzer, two_color_image):
        result = analyzer.analyze_image(two_color_image)
        total = sum(c.weight for c in result.colors)
        assert abs(total - 100.0) < 0.1

    def test_invalid_sort_raises(self, analyzer, red_image):
        with pytest.raises(ValueError, match="sort_by"):
            analyzer.analyze_image(red_image, sort_by="luminance")

    @pytest.mark.parametrize("bad_sort", [None, 123, ["hue"], {"hue"}])
    def test_non_string_sort_raises(self, analyzer, red_image, bad_sort):
        with pytest.raises(ValueError, match="sort_by"):
            analyzer.analyze_image(red_image, sort_by=bad_sort)

    def test_max_colors_bool_raises(self, analyzer, red_image):
        # bool is an int subclass; True must not be accepted as a palette size
        with pytest.raises(ValueError, match="max_colors"):
            analyzer.analyze_image(red_image, max_colors=True)

    def test_max_colors_above_256_raises(self, analyzer, red_image):
        with pytest.raises(ValueError, match="max_colors"):
            analyzer.analyze_image(red_image, max_colors=257)

    def test_max_colors_negative_raises(self, analyzer, red_image):
        with pytest.raises(ValueError, match="max_colors"):
            analyzer.analyze_image(red_image, max_colors=-1)

    def test_max_colors_fractional_raises(self, analyzer, red_image):
        # 1.5 passes a bare range check but is not a valid palette size
        with pytest.raises(ValueError, match="max_colors"):
            analyzer.analyze_image(red_image, max_colors=1.5)

    def test_missing_file_returns_none(self, analyzer, tmp_path):
        result = analyzer.analyze_image(tmp_path / "nonexistent.png")
        assert result is None

    def test_max_colors_reduces_palette(self, analyzer, two_color_image):
        result = analyzer.analyze_image(two_color_image, max_colors=2)
        assert result is not None
        assert len(result.colors) <= 2

    def test_sort_by_frequency(self, analyzer, two_color_image):
        result = analyzer.analyze_image(two_color_image, sort_by="frequency")
        freqs = [c.weight for c in result.colors]
        assert freqs == sorted(freqs, reverse=True)

    def test_records_sort_by(self, analyzer, red_image):
        assert analyzer.analyze_image(red_image).sort_by == "frequency"
        assert analyzer.analyze_image(red_image, sort_by="hue").sort_by == "hue"

    def test_harmonies_present_for_first_color(self, analyzer, red_image):
        result = analyzer.analyze_image(red_image)
        assert result.colors[0].harmonies != {}

    def test_harmonies_absent_beyond_limit(self, analyzer, tmp_path):
        # Build an image with more than HARMONY_LIMIT unique colors
        from color_analysis_tool.analyzer import HARMONY_LIMIT

        size = HARMONY_LIMIT + 10
        img = Image.new("RGB", (size, 1))
        for x in range(size):
            img.putpixel((x, 0), (x, x, x))
        path = tmp_path / "many_colors.png"
        img.save(path)
        result = analyzer.analyze_image(path)
        assert result is not None
        # Colors beyond HARMONY_LIMIT should have empty harmonies
        for color in result.colors[HARMONY_LIMIT:]:
            assert color.harmonies == {}


class TestAlphaChannel:
    def test_dominant_color_ignores_transparent_pixels(self, analyzer, mixed_alpha_image):
        # Regression: transparent pixels outnumber red 60:40 but must not win
        result = analyzer.analyze_image(mixed_alpha_image)
        assert result.dominant_color == (255, 0, 0)

    def test_transparent_pixels_excluded_from_colors(self, analyzer, mixed_alpha_image):
        result = analyzer.analyze_image(mixed_alpha_image)
        assert len(result.colors) == 1
        assert result.colors[0].rgb == (255, 0, 0)

    def test_frequency_relative_to_visible_pixels(self, analyzer, mixed_alpha_image):
        # 40 visible pixels out of 100 total; frequency must be 100%, not 40%
        result = analyzer.analyze_image(mixed_alpha_image)
        assert result.colors[0].weight == 100.0

    def test_partially_transparent_pixels_are_visible(self, analyzer, tmp_path):
        # Any pixel with alpha > 0 counts as visible
        img = Image.new("RGBA", (10, 10), color=(0, 0, 255, 1))
        path = tmp_path / "barely_visible.png"
        img.save(path)
        result = analyzer.analyze_image(path)
        assert result.dominant_color == (0, 0, 255)
        assert result.colors[0].weight == 100.0

    def test_fully_transparent_image_returns_empty_palette(self, analyzer, fully_transparent_image):
        result = analyzer.analyze_image(fully_transparent_image)
        assert result is not None
        assert result.colors == []
        assert result.dominant_color is None

    def test_fully_transparent_image_json_output(self, analyzer, fully_transparent_image, tmp_path):
        info = analyzer.analyze_image(fully_transparent_image)
        analyzer.save_analysis(tmp_path, info, output_format="json")
        data = json.loads((tmp_path / "transparent.png_analysis.json").read_text())
        assert data["dominant_color"] is None
        assert data["colors"] == []

    @pytest.mark.parametrize("extractor", ["perceptual", "legacy"])
    def test_palette_reduction_preserves_alpha(self, analyzer, mixed_alpha_image, extractor):
        # Regression: --colors N must not turn transparent pixels opaque black
        # (the original bug lived in the legacy quantization path)
        result = analyzer.analyze_image(mixed_alpha_image, max_colors=4, extractor=extractor)
        assert result.dominant_color == (255, 0, 0)
        assert len(result.colors) == 1
        assert result.colors[0].weight == 100.0

    @pytest.mark.parametrize("extractor", ["perceptual", "legacy"])
    def test_reduced_fully_transparent_image(self, analyzer, fully_transparent_image, extractor):
        result = analyzer.analyze_image(fully_transparent_image, max_colors=4, extractor=extractor)
        assert result is not None
        assert result.colors == []
        assert result.dominant_color is None

    @pytest.mark.parametrize("extractor", ["perceptual", "legacy"])
    def test_transparent_payload_does_not_shift_palette(self, analyzer, tmp_path, extractor):
        # Regression: noisy RGB payloads under fully transparent pixels must
        # not consume palette slots or blend visible colors during palette
        # reduction (the original bug lived in the legacy quantization path)
        img = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
        for y in range(4):
            for x in range(8):
                img.putpixel(
                    (x, y),
                    (
                        (x * 37 + y * 91) % 256,
                        (x * 53 + y * 17) % 256,
                        (x * 11 + y * 71) % 256,
                        0,
                    ),
                )
        visible = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]
        for y in range(4, 8):
            for x in range(8):
                img.putpixel((x, y), visible[x // 2] + (255,))
        path = tmp_path / "noisy_alpha.png"
        img.save(path)
        result = analyzer.analyze_image(path, max_colors=5, extractor=extractor)
        assert {c.rgb for c in result.colors} == set(visible)
        assert result.dominant_color in visible

    def test_same_rgb_different_alpha_merges(self, analyzer, tmp_path):
        # Regression: pixels sharing an RGB value but differing in (non-zero)
        # alpha must aggregate into one entry, not split into duplicates
        img = Image.new("RGBA", (10, 10), (255, 0, 0, 255))
        for y in range(6, 10):
            for x in range(10):
                img.putpixel((x, y), (255, 0, 0, 128))
        path = tmp_path / "anti_aliased.png"
        img.save(path)
        result = analyzer.analyze_image(path)
        assert len(result.colors) == 1
        assert result.colors[0].rgb == (255, 0, 0)
        assert result.colors[0].weight == 100.0
        assert result.dominant_color == (255, 0, 0)


class TestCompositeAlphaPolicy:
    @pytest.mark.parametrize("extractor", ["perceptual", "legacy"])
    def test_antialiased_edges_composite_over_background(self, analyzer, tmp_path, extractor):
        # Pillow alpha_composite over opaque white: alpha 128 blends to
        # (255, 127, 127) and alpha 1 to (255, 254, 254); alpha 0 is excluded.
        img = Image.new("RGBA", (6, 1))
        pixels = [
            (255, 0, 0, 255),
            (255, 0, 0, 255),
            (255, 0, 0, 128),
            (255, 0, 0, 1),
            (0, 0, 0, 0),
            (255, 255, 255, 0),
        ]
        for x, pixel in enumerate(pixels):
            img.putpixel((x, 0), pixel)
        path = tmp_path / "antialiased.png"
        img.save(path)
        result = analyzer.analyze_image(
            path,
            extractor=extractor,
            alpha_policy="composite",
            background="#ffffff",
        )
        assert {c.rgb: c.weight for c in result.colors} == {
            (255, 0, 0): 50.0,
            (255, 127, 127): 25.0,
            (255, 254, 254): 25.0,
        }
        assert result.dominant_color == (255, 0, 0)
        assert result.run_configuration.alpha_policy == "composite"
        assert result.run_configuration.background == "#ffffff"

    @pytest.mark.parametrize("extractor", ["perceptual", "legacy"])
    def test_low_alpha_payloads_are_composited(self, analyzer, tmp_path, extractor):
        # Low-alpha payloads still composite over the declared background.
        img = Image.new("RGBA", (2, 1))
        img.putpixel((0, 0), (255, 0, 0, 1))
        img.putpixel((1, 0), (255, 0, 0, 127))
        path = tmp_path / "low_alpha.png"
        img.save(path)
        result = analyzer.analyze_image(
            path,
            extractor=extractor,
            alpha_policy="composite",
            background="ffffff",
        )
        assert {c.rgb: c.weight for c in result.colors} == {
            (255, 254, 254): 50.0,
            (255, 128, 128): 50.0,
        }
        assert sum(c.weight for c in result.colors) == pytest.approx(100.0)
        assert result.dominant_color == (255, 128, 128)
        assert result.run_configuration.background == "#ffffff"

    @pytest.mark.parametrize("extractor", ["perceptual", "legacy"])
    def test_transparent_background_logo_does_not_flood_palette(
        self, analyzer, tmp_path, extractor
    ):
        # 80 fully transparent white pixels, 12 opaque blue, 8 half-alpha blue.
        img = Image.new("RGBA", (10, 10), (255, 255, 255, 0))
        coordinates = [(x, y) for y in range(10) for x in range(10)]
        for x, y in coordinates[:12]:
            img.putpixel((x, y), (0, 0, 255, 255))
        for x, y in coordinates[12:20]:
            img.putpixel((x, y), (0, 0, 255, 128))
        path = tmp_path / "logo.png"
        img.save(path)
        result = analyzer.analyze_image(
            path,
            extractor=extractor,
            alpha_policy="composite",
            background="#ffffff",
        )
        assert {c.rgb: c.weight for c in result.colors} == {
            (0, 0, 255): 60.0,
            (127, 127, 255): 40.0,
        }
        assert (255, 255, 255) not in {c.rgb for c in result.colors}
        assert sum(c.weight for c in result.colors) == pytest.approx(100.0)
        assert result.dominant_color == (0, 0, 255)

    @pytest.mark.parametrize("extractor", ["perceptual", "legacy"])
    def test_same_rgb_different_alpha_splits_under_composite(self, analyzer, tmp_path, extractor):
        # Unlike the visible policy, differing alpha blends to distinct RGB values.
        img = Image.new("RGBA", (10, 10), (255, 0, 0, 255))
        for y in range(6, 10):
            for x in range(10):
                img.putpixel((x, y), (255, 0, 0, 128))
        path = tmp_path / "split_alpha.png"
        img.save(path)
        result = analyzer.analyze_image(
            path,
            extractor=extractor,
            alpha_policy="composite",
            background="#ffffff",
        )
        assert {c.rgb: c.weight for c in result.colors} == {
            (255, 0, 0): 60.0,
            (255, 127, 127): 40.0,
        }
        assert result.dominant_color == (255, 0, 0)

    @pytest.mark.parametrize("extractor", ["perceptual", "legacy"])
    def test_fully_transparent_image_stays_empty_under_composite(
        self, analyzer, fully_transparent_image, extractor
    ):
        result = analyzer.analyze_image(
            fully_transparent_image,
            extractor=extractor,
            alpha_policy="composite",
            background="#ffffff",
        )
        assert result.colors == []
        assert result.dominant_color is None
        assert result.run_configuration.alpha_policy == "composite"
        assert result.run_configuration.background == "#ffffff"

    def test_legacy_quantization_uses_composited_pixels(self, analyzer, tmp_path):
        # 8x8 red ramp with row alpha 32..255. Pillow alpha_composite over
        # white produces the reference RGB image; median-cut must cluster
        # those blended colors rather than the raw RGB payload.
        img = Image.new("RGBA", (8, 8))
        for y, alpha in enumerate([32, 64, 96, 128, 160, 192, 224, 255]):
            for x in range(8):
                img.putpixel((x, y), (255, 0, 0, alpha))
        source = tmp_path / "alpha_ramp.png"
        img.save(source)
        composited = Image.alpha_composite(
            Image.new("RGBA", img.size, (255, 255, 255, 255)), img
        ).convert("RGB")
        opaque = tmp_path / "opaque_ramp.png"
        composited.save(opaque)

        composite = analyzer.analyze_image(
            source,
            extractor="legacy",
            max_colors=2,
            alpha_policy="composite",
            background="#ffffff",
        )
        reference = analyzer.analyze_image(opaque, extractor="legacy", max_colors=2)
        visible = analyzer.analyze_image(source, extractor="legacy", max_colors=2)

        assert {c.rgb: c.weight for c in composite.colors} == {
            c.rgb: c.weight for c in reference.colors
        }
        assert {c.rgb: c.weight for c in composite.colors} == {
            (255, 159, 159): 62.5,
            (255, 31, 31): 37.5,
        }
        assert all(c.rgb[1] > 0 and c.rgb[2] > 0 for c in composite.colors)
        assert composite.run_configuration.alpha_policy == "composite"
        assert {c.rgb for c in visible.colors} == {(255, 0, 0)}

    def test_contrast_is_computed_after_compositing(self, analyzer, tmp_path):
        img = Image.new("RGBA", (5, 5), (0, 0, 255, 128))
        path = tmp_path / "semi_blue.png"
        img.save(path)
        visible = analyzer.analyze_image(path)
        composite = analyzer.analyze_image(path, alpha_policy="composite", background="#ffffff")

        assert visible.colors[0].rgb == (0, 0, 255)
        assert composite.colors[0].rgb == (127, 127, 255)
        assert composite.colors[0].hex == "#7f7fff"
        assert composite.colors[0].contrast == contrast_report((127, 127, 255), (127, 127, 255))
        assert composite.colors[0].contrast != visible.colors[0].contrast
        assert composite.colors[0].contrast.on_white.wcag_ratio == pytest.approx(3.29, abs=0.01)
        assert composite.colors[0].contrast.on_black.wcag_ratio == pytest.approx(6.38, abs=0.01)
        assert composite.colors[0].contrast.on_white.apca_lc == pytest.approx(60.0, abs=0.1)
        assert composite.colors[0].contrast.on_black.apca_lc == pytest.approx(-41.7, abs=0.1)
        assert visible.colors[0].contrast.on_white.wcag_ratio == pytest.approx(8.59, abs=0.01)

    @pytest.mark.parametrize("extractor", ["perceptual", "legacy"])
    def test_semi_transparent_blue_composites_over_black(self, analyzer, tmp_path, extractor):
        # Pillow alpha_composite of (0, 0, 255, 128) over opaque black is
        # (0, 0, 128); dominant color and contrast use the blended RGB.
        img = Image.new("RGBA", (5, 5), (0, 0, 255, 128))
        path = tmp_path / "semi_blue_black.png"
        img.save(path)
        result = analyzer.analyze_image(
            path,
            extractor=extractor,
            alpha_policy="composite",
            background="#000000",
        )
        assert [c.rgb for c in result.colors] == [(0, 0, 128)]
        assert result.colors[0].weight == 100.0
        assert result.colors[0].hex == "#000080"
        assert result.dominant_color == (0, 0, 128)
        assert result.colors[0].contrast == contrast_report((0, 0, 128), (0, 0, 128))
        assert result.colors[0].contrast != contrast_report((0, 0, 255), (0, 0, 255))
        assert result.colors[0].contrast.on_white.wcag_ratio == pytest.approx(16.01, abs=0.01)
        assert result.colors[0].contrast.on_black.wcag_ratio == pytest.approx(1.31, abs=0.01)
        assert result.run_configuration.background == "#000000"

    @pytest.mark.parametrize("extractor", ["perceptual", "legacy"])
    def test_composite_alpha_strip_blends_each_alpha_value(self, analyzer, tmp_path, extractor):
        # Alpha 0 stays hidden; alphas 1, 127, 128, and 255 blend to exact
        # blue over black values on both extractors.
        alphas = [0, 1, 127, 128, 255]
        img = Image.new("RGBA", (len(alphas), 1))
        for x, alpha in enumerate(alphas):
            img.putpixel((x, 0), (0, 0, 255, alpha))
        path = tmp_path / "alpha_strip.png"
        img.save(path)
        result = analyzer.analyze_image(
            path,
            extractor=extractor,
            alpha_policy="composite",
            background="#000000",
        )
        assert {c.rgb: c.weight for c in result.colors} == {
            (0, 0, 1): 25.0,
            (0, 0, 127): 25.0,
            (0, 0, 128): 25.0,
            (0, 0, 255): 25.0,
        }
        assert (0, 0, 0) not in {c.rgb for c in result.colors}


class TestAlphaPolicyHelper:
    def test_visible_policy_returns_same_image(self):
        img = Image.new("RGBA", (2, 1), (255, 0, 0, 128))
        assert _apply_alpha_policy(img, "visible") is img

    def test_composite_policy_requires_background(self):
        img = Image.new("RGBA", (2, 1), (255, 0, 0, 128))
        with pytest.raises(ValueError, match="background"):
            _apply_alpha_policy(img, "composite")

    def test_composite_policy_restores_original_alpha_channel(self):
        img = Image.new("RGBA", (2, 1))
        img.putpixel((0, 0), (0, 0, 255, 128))
        img.putpixel((1, 0), (0, 0, 255, 0))
        result = _apply_alpha_policy(img, "composite", (255, 255, 255))
        assert result.mode == "RGBA"
        assert result.getpixel((0, 0)) == (127, 127, 255, 128)
        assert result.getpixel((1, 0)) == (255, 255, 255, 0)

    def test_composite_policy_blends_over_non_white_background(self):
        img = Image.new("RGBA", (2, 1), (0, 0, 255, 128))
        img.putpixel((1, 0), (0, 0, 255, 0))
        result = _apply_alpha_policy(img, "composite", (0, 0, 0))
        assert result.mode == "RGBA"
        assert result.getpixel((0, 0)) == (0, 0, 128, 128)
        assert result.getpixel((1, 0)) == (0, 0, 0, 0)

    def test_composite_policy_accepts_rgb_input(self):
        img = Image.new("RGB", (2, 1), (0, 0, 255))
        result = _apply_alpha_policy(img, "composite", (0, 0, 0))
        assert result.mode == "RGBA"
        assert result.getpixel((0, 0)) == (0, 0, 255, 255)

    def test_unknown_policy_is_rejected(self):
        img = Image.new("RGBA", (2, 1), (255, 0, 0, 128))
        with pytest.raises(ValueError, match="alpha_policy"):
            _apply_alpha_policy(img, "magic")


class TestSortOrders:
    def test_sort_by_hue_ascending(self, analyzer, tmp_path):
        # OkLCh hue puts the magenta-red (0.67 deg) before blue (264.05 deg);
        # their HSV hues (330 and 240 deg) produce the opposite order
        path = _make_two_color_image(tmp_path / "hue.png", (0, 0, 64), (128, 0, 64))
        result = analyzer.analyze_image(path, sort_by="hue")
        assert [c.rgb for c in result.colors] == [(128, 0, 64), (0, 0, 64)]

    def test_sort_by_hue_places_achromatic_colors_at_zero(self, analyzer, tmp_path):
        path = _make_two_color_image(tmp_path / "hue_gray.png", (255, 0, 0), (255, 255, 255))
        result = analyzer.analyze_image(path, sort_by="hue")
        assert [c.rgb for c in result.colors] == [(255, 255, 255), (255, 0, 0)]
        assert result.colors[0].oklch[2] == 0.0

    def test_sort_by_saturation_descending(self, analyzer, tmp_path):
        # OkLCh chroma puts light blue (0.1837) before dark red (0.0957);
        # HSV saturation (0.498 and 1.0) produces the opposite order
        path = _make_two_color_image(tmp_path / "sat.png", (64, 0, 0), (128, 128, 255))
        result = analyzer.analyze_image(path, sort_by="saturation")
        assert [c.rgb for c in result.colors] == [(128, 128, 255), (64, 0, 0)]

    def test_sort_by_brightness_descending(self, analyzer, tmp_path):
        # OkLCh lightness puts dark yellow (0.5807) before blue (0.3764);
        # HSV value (0.502 and 0.784) produces the opposite order
        path = _make_two_color_image(tmp_path / "bri.png", (128, 128, 0), (0, 0, 200))
        result = analyzer.analyze_image(path, sort_by="brightness")
        assert [c.rgb for c in result.colors] == [(128, 128, 0), (0, 0, 200)]

    def test_dominant_color_independent_of_sort(self, analyzer, tmp_path):
        # Green wins by frequency (80%) even though red sorts first by hue
        img = Image.new("RGB", (10, 10), color=(255, 0, 0))
        for y in range(10):
            for x in range(2, 10):
                img.putpixel((x, y), (0, 255, 0))
        path = tmp_path / "mixed.png"
        img.save(path)
        result = analyzer.analyze_image(path, sort_by="hue")
        assert result.dominant_color == (0, 255, 0)
        assert result.colors[0].rgb == (255, 0, 0)


class TestImageModes:
    def test_grayscale_image(self, analyzer, tmp_path):
        img = Image.new("L", (10, 10), color=200)
        path = tmp_path / "gray.png"
        img.save(path)
        result = analyzer.analyze_image(path)
        assert result.dominant_color == (200, 200, 200)

    def test_palette_image(self, analyzer, tmp_path):
        img = Image.new("P", (10, 10), color=0)
        img.putpalette([255, 0, 0] + [0, 0, 0] * 255)  # palette index 0 = red
        path = tmp_path / "palette.png"
        img.save(path)
        result = analyzer.analyze_image(path)
        assert result.dominant_color == (255, 0, 0)

    def test_la_image(self, analyzer, tmp_path):
        img = Image.new("LA", (10, 10), color=(200, 255))
        path = tmp_path / "la.png"
        img.save(path)
        result = analyzer.analyze_image(path)
        assert result.dominant_color == (200, 200, 200)

    def test_corrupt_file_returns_none(self, analyzer, tmp_path):
        path = tmp_path / "corrupt.png"
        path.write_bytes(b"not actually an image")
        assert analyzer.analyze_image(path) is None


class TestDecompressionBombGuard:
    def test_import_does_not_change_max_image_pixels(self):
        # The package must not mutate Pillow's global decompression-bomb
        # limit at import time; a fresh interpreter detects import-time
        # side effects that the already-imported test process cannot
        code = (
            "from PIL import Image; "
            "before = Image.MAX_IMAGE_PIXELS; "
            "import color_analysis_tool.analyzer; "
            "import color_analysis_tool.cli; "
            "assert Image.MAX_IMAGE_PIXELS == before, "
            "(before, Image.MAX_IMAGE_PIXELS)"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr

    def test_image_limit_error_is_oserror(self):
        assert issubclass(ImageLimitError, OSError)
        assert isinstance(ImageLimitError("exceeds limit"), OSError)

    def test_oversized_image_returns_none(self, analyzer, red_image, monkeypatch, caplog):
        # DecompressionBombError is not an OSError subclass; it is translated
        # into an ImageLimitError and logged instead of aborting analysis
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        expected = (
            "Image has 100 pixels, exceeding the effective limit of 10 pixels "
            "(Pillow's default pixel limit). Pillow's hard limit is 20 pixels "
            "(twice its default limit). Downscale the image because Pillow rejects "
            "images above its hard limit."
        )
        with caplog.at_level(logging.ERROR):
            assert analyzer.analyze_image(red_image) is None
        assert expected in caplog.text
        assert "--allow-large-images" not in caplog.text
        assert "DOS attack" not in caplog.text
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_oversized_image_raises_clear_error_when_errors_requested(
        self, analyzer, red_image, monkeypatch
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(red_image, _raise_errors=True)
        message = str(excinfo.value)
        assert message == (
            "Image has 100 pixels, exceeding the effective limit of 10 pixels "
            "(Pillow's default pixel limit). Pillow's hard limit is 20 pixels "
            "(twice its default limit). Downscale the image because Pillow rejects "
            "images above its hard limit."
        )
        assert "--allow-large-images" not in message
        assert "DOS attack" not in message
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_hard_threshold_default_wording_reports_both_limits(
        self, analyzer, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        path = tmp_path / "huge.png"
        Image.new("RGB", (4, 6), color=(255, 0, 0)).save(path)
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(path, _raise_errors=True)
        message = str(excinfo.value)
        assert message == (
            "Image has 24 pixels, exceeding the effective limit of 10 pixels "
            "(Pillow's default pixel limit). Pillow's hard limit is 20 pixels "
            "(twice its default limit). Downscale the image because Pillow rejects "
            "images above its hard limit."
        )
        assert "--allow-large-images" not in message
        assert "DOS attack" not in message
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_warning_band_image_returns_none(self, analyzer, tmp_path, monkeypatch, caplog):
        # Warning-band images are rejected before decoding by the explicit
        # size check, with a clear message that names the opt-in flag
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        path = tmp_path / "warning.png"
        Image.new("RGB", (4, 3), color=(255, 0, 0)).save(path)
        convert_calls = []

        def record_convert(image, input_profile):
            convert_calls.append(input_profile)
            raise AssertionError("convert_image_to_srgb must not run")

        monkeypatch.setattr(analyzer_module, "convert_image_to_srgb", record_convert)
        with caplog.at_level(logging.ERROR):
            assert analyzer.analyze_image(path) is None
        assert convert_calls == []
        assert (
            "Image has 12 pixels, exceeding the effective limit of 10 pixels "
            "(Pillow's default pixel limit). Downscale the image, or pass "
            "--allow-large-images to accept images in Pillow's warning band "
            "up to 20 pixels (twice the default limit)."
        ) in caplog.text
        assert "DOS attack" not in caplog.text
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_warning_band_image_raises_when_errors_requested(self, analyzer, tmp_path, monkeypatch):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        path = tmp_path / "warning.png"
        Image.new("RGB", (4, 3), color=(255, 0, 0)).save(path)
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(path, _raise_errors=True)
        message = str(excinfo.value)
        assert message == (
            "Image has 12 pixels, exceeding the effective limit of 10 pixels "
            "(Pillow's default pixel limit). Downscale the image, or pass "
            "--allow-large-images to accept images in Pillow's warning band "
            "up to 20 pixels (twice the default limit)."
        )
        assert "DOS attack" not in message
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_allow_large_images_accepts_warning_band_up_to_twice_default(
        self, analyzer, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        warning = tmp_path / "warning.png"
        Image.new("RGB", (4, 3), color=(255, 0, 0)).save(warning)
        boundary = tmp_path / "boundary.png"
        Image.new("RGB", (5, 4), color=(0, 255, 0)).save(boundary)
        warning_result = analyzer.analyze_image(warning, allow_large_images=True)
        assert warning_result is not None
        assert warning_result.dimensions == (4, 3)
        assert warning_result.run_configuration.allow_large_images is True
        boundary_result = analyzer.analyze_image(boundary, allow_large_images=True)
        assert boundary_result is not None
        assert boundary_result.dimensions == (5, 4)
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_allow_large_images_accepts_warning_band_tiff(
        self, analyzer, tmp_path, monkeypatch, caplog, capsys
    ):
        # TIFF rechecks Pillow's global pixel limit while decoding, so the
        # allowed warning band must suppress the warning during decode too
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        path = tmp_path / "warning.tiff"
        Image.new("RGB", (4, 3), color=(255, 0, 0)).save(path)
        with caplog.at_level(logging.ERROR):
            result = analyzer.analyze_image(path, allow_large_images=True)
        assert isinstance(result, ImageInfo)
        assert result.dimensions == (4, 3)
        assert result.dominant_color == (255, 0, 0)
        assert result.run_configuration.allow_large_images is True
        assert "DOS attack" not in caplog.text
        assert "DOS attack" not in capsys.readouterr().err
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_warning_band_tiff_is_rejected_by_default_with_clear_error(
        self, analyzer, tmp_path, monkeypatch, caplog
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        path = tmp_path / "warning.tiff"
        Image.new("RGB", (4, 3), color=(255, 0, 0)).save(path)
        expected = (
            "Image has 12 pixels, exceeding the effective limit of 10 pixels "
            "(Pillow's default pixel limit). Downscale the image, or pass "
            "--allow-large-images to accept images in Pillow's warning band "
            "up to 20 pixels (twice the default limit)."
        )
        with caplog.at_level(logging.ERROR):
            assert analyzer.analyze_image(path) is None
        assert expected in caplog.text
        assert "DOS attack" not in caplog.text
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(path, _raise_errors=True)
        assert str(excinfo.value) == expected
        assert "DOS attack" not in str(excinfo.value)
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_escaping_decompression_bomb_warning_is_translated(
        self, analyzer, tmp_path, monkeypatch, caplog
    ):
        # Warnings-as-errors raises DecompressionBombWarning as an exception;
        # it must translate with warning-band guidance without raw wording
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        path = tmp_path / "small.png"
        Image.new("RGB", (2, 2), color=(255, 0, 0)).save(path)
        raw_message = (
            "Image size (12 pixels) exceeds limit of 10 pixels, "
            "could be decompression bomb DOS attack."
        )

        def warn_on_convert(image, input_profile):
            warnings.warn(raw_message, Image.DecompressionBombWarning, stacklevel=2)
            raise AssertionError("convert_image_to_srgb must not return after warning")

        monkeypatch.setattr(analyzer_module, "convert_image_to_srgb", warn_on_convert)
        expected = (
            "Image has 12 pixels, exceeding the effective limit of 10 pixels "
            "(Pillow's default pixel limit). Downscale the image, or pass "
            "--allow-large-images to accept images in Pillow's warning band "
            "up to 20 pixels (twice the default limit)."
        )
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with caplog.at_level(logging.ERROR):
                assert analyzer.analyze_image(path) is None
        assert expected in caplog.text
        assert "DOS attack" not in caplog.text
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with pytest.raises(ImageLimitError) as excinfo:
                analyzer.analyze_image(path, _raise_errors=True)
        assert str(excinfo.value) == expected
        assert "DOS attack" not in str(excinfo.value)
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_allow_large_images_rejects_images_above_hard_threshold(
        self, analyzer, tmp_path, monkeypatch, caplog
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        path = tmp_path / "huge.png"
        Image.new("RGB", (4, 6), color=(255, 0, 0)).save(path)
        expected = (
            "Image has 24 pixels, exceeding the effective limit of 20 pixels "
            "(Pillow's hard limit, twice its default limit). Downscale the image "
            "because Pillow rejects images above its hard limit."
        )
        with caplog.at_level(logging.ERROR):
            assert analyzer.analyze_image(path, allow_large_images=True) is None
        assert expected in caplog.text
        assert "--allow-large-images" not in caplog.text
        assert "DOS attack" not in caplog.text
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(path, allow_large_images=True, _raise_errors=True)
        assert str(excinfo.value) == expected
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_hard_threshold_with_tighter_pixel_budget_reports_both_limits(
        self, analyzer, tmp_path, monkeypatch, caplog
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        path = tmp_path / "huge.png"
        Image.new("RGB", (4, 6), color=(255, 0, 0)).save(path)
        expected = (
            "Image has 24 pixels, exceeding the effective limit of 11 pixels "
            "(--max-pixels). Pillow's hard limit is 20 pixels (twice its default limit). "
            "Downscale the image or raise the --max-pixels budget; images above Pillow's "
            "hard limit still require downscaling even if the budget is raised."
        )
        with caplog.at_level(logging.ERROR):
            assert analyzer.analyze_image(path, allow_large_images=True, max_pixels=11) is None
        assert expected in caplog.text
        assert "DOS attack" not in caplog.text
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(path, allow_large_images=True, max_pixels=11, _raise_errors=True)
        assert str(excinfo.value) == expected
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_allow_large_images_with_tighter_pixel_budget_still_fails(
        self, analyzer, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        path = tmp_path / "warning.png"
        Image.new("RGB", (4, 3), color=(255, 0, 0)).save(path)
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(path, allow_large_images=True, max_pixels=11, _raise_errors=True)
        assert str(excinfo.value) == (
            "Image has 12 pixels, exceeding the effective limit of 11 pixels "
            "(--max-pixels). Downscale the image or raise the --max-pixels budget."
        )
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_allow_large_images_with_tighter_memory_budget_still_fails(
        self, analyzer, tmp_path, monkeypatch
    ):
        # Use a large Pillow ceiling so the one-MiB memory budget is the
        # effective limit for a 513x512 image (262656 pixels).
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10_000_000)
        path = tmp_path / "large.png"
        Image.new("RGB", (513, 512), color=(0, 0, 255)).save(path)
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(
                path, allow_large_images=True, max_memory_mb=1, _raise_errors=True
            )
        assert str(excinfo.value) == (
            "Image has 262656 pixels, exceeding the effective limit of 262144 pixels "
            "(--max-memory-mb 1 MB (derived 262144 pixels at 4 bytes per pixel)). "
            "Downscale the image or raise the --max-memory-mb budget."
        )
        assert Image.MAX_IMAGE_PIXELS == 10_000_000

    def test_explicit_pixel_budget_tied_to_pillow_default_mentions_allow_large_images(
        self, analyzer, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        path = tmp_path / "warning.png"
        Image.new("RGB", (4, 3), color=(255, 0, 0)).save(path)
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(path, max_pixels=10, _raise_errors=True)
        assert str(excinfo.value) == (
            "Image has 12 pixels, exceeding the effective limit of 10 pixels (--max-pixels). "
            "Downscale the image, or raise the --max-pixels budget and pass "
            "--allow-large-images to accept images in Pillow's warning band up to 20 pixels "
            "(twice the default limit)."
        )
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_explicit_sub_default_pixel_budget_in_warning_band_mentions_allow_large_images(
        self, analyzer, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        path = tmp_path / "warning.png"
        Image.new("RGB", (4, 3), color=(255, 0, 0)).save(path)
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(path, max_pixels=5, _raise_errors=True)
        message = str(excinfo.value)
        assert message == (
            "Image has 12 pixels, exceeding the effective limit of 5 pixels (--max-pixels). "
            "Downscale the image, or raise the --max-pixels budget and pass "
            "--allow-large-images to accept images in Pillow's warning band up to 20 pixels "
            "(twice the default limit)."
        )
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_explicit_sub_default_pixel_budget_at_or_below_default_keeps_short_message(
        self, analyzer, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        path = tmp_path / "small.png"
        Image.new("RGB", (4, 2), color=(255, 0, 0)).save(path)
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(path, max_pixels=5, _raise_errors=True)
        message = str(excinfo.value)
        assert message == (
            "Image has 8 pixels, exceeding the effective limit of 5 pixels "
            "(--max-pixels). Downscale the image or raise the --max-pixels budget."
        )
        assert "--allow-large-images" not in message
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_explicit_sub_default_pixel_budget_above_hard_ceiling_omits_allow_large_images(
        self, analyzer, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        path = tmp_path / "huge.png"
        Image.new("RGB", (4, 6), color=(255, 0, 0)).save(path)
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(path, max_pixels=5, _raise_errors=True)
        message = str(excinfo.value)
        assert message == (
            "Image has 24 pixels, exceeding the effective limit of 5 pixels (--max-pixels). "
            "Pillow's hard limit is 20 pixels (twice its default limit). "
            "Downscale the image or raise the --max-pixels budget; images above Pillow's "
            "hard limit still require downscaling even if the budget is raised."
        )
        assert "--allow-large-images" not in message
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_max_image_pixels_none_disables_pillow_ceiling(self, analyzer, red_image, monkeypatch):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", None)
        assert analyzer.analyze_image(red_image) is not None
        assert analyzer.analyze_image(red_image, allow_large_images=True) is not None
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(red_image, max_pixels=50, _raise_errors=True)
        assert str(excinfo.value) == (
            "Image has 100 pixels, exceeding the effective limit of 50 pixels "
            "(--max-pixels). Downscale the image or raise the --max-pixels budget."
        )
        assert Image.MAX_IMAGE_PIXELS is None

    def test_decompression_bomb_error_translation_branches(self):
        with_message = _translate_decompression_bomb_error(
            Image.DecompressionBombError(
                "Image size (24 pixels) exceeds limit of 20 pixels, "
                "could be decompression bomb DOS attack."
            ),
            None,
        )
        assert isinstance(with_message, ImageLimitError)
        assert str(with_message) == (
            "Image has 24 pixels, exceeding the effective limit of 10 pixels "
            "(Pillow's default pixel limit). Pillow's hard limit is 20 pixels "
            "(twice its default limit). Downscale the image because Pillow rejects "
            "images above its hard limit."
        )
        assert "DOS attack" not in str(with_message)

        hard_limit = _translate_decompression_bomb_error(
            Image.DecompressionBombError(
                "Image size (24 pixels) exceeds limit of 20 pixels, "
                "could be decompression bomb DOS attack."
            ),
            _PixelLimit(20, "Pillow's hard limit, twice its default limit", "pillow_hard"),
        )
        assert str(hard_limit) == (
            "Image has 24 pixels, exceeding the effective limit of 20 pixels "
            "(Pillow's hard limit, twice its default limit). Downscale the image "
            "because Pillow rejects images above its hard limit."
        )

        fallback_limit = _translate_decompression_bomb_error(
            Image.DecompressionBombError("Image size (24 pixels) exceeds something"),
            _PixelLimit(limit=11, source="--max-pixels", kind="max_pixels"),
        )
        assert str(fallback_limit) == (
            "Image has 24 pixels, exceeding the effective limit of 11 pixels "
            "(--max-pixels). Downscale the image or raise the --max-pixels budget; "
            "images above Pillow's hard limit still require downscaling even if the "
            "budget is raised."
        )

        explicit_memory = _translate_decompression_bomb_error(
            Image.DecompressionBombError(
                "Image size (420000 pixels) exceeds limit of 400000 pixels, "
                "could be decompression bomb DOS attack."
            ),
            _PixelLimit(
                limit=262144,
                source="--max-memory-mb 1 MB (derived 262144 pixels at 4 bytes per pixel)",
                kind="max_memory_mb",
            ),
        )
        assert str(explicit_memory) == (
            "Image has 420000 pixels, exceeding the effective limit of 262144 pixels "
            "(--max-memory-mb 1 MB (derived 262144 pixels at 4 bytes per pixel)). "
            "Pillow's hard limit is 400000 pixels (twice its default limit). "
            "Downscale the image or raise the --max-memory-mb budget; images above "
            "Pillow's hard limit still require downscaling even if the budget is raised."
        )

        explicit_at_hard_limit = _translate_decompression_bomb_error(
            Image.DecompressionBombError(
                "Image size (24 pixels) exceeds limit of 20 pixels, "
                "could be decompression bomb DOS attack."
            ),
            _PixelLimit(limit=20, source="--max-pixels", kind="max_pixels"),
        )
        assert str(explicit_at_hard_limit) == (
            "Image has 24 pixels, exceeding the effective limit of 20 pixels "
            "(--max-pixels). Downscale the image because it exceeds Pillow's "
            "hard limit of 20 pixels."
        )
        assert "raise the --max-pixels budget" not in str(explicit_at_hard_limit)
        assert "DOS attack" not in str(explicit_at_hard_limit)

        default_fallback = _translate_decompression_bomb_error(
            Image.DecompressionBombError("exceeds something"),
            _PixelLimit(10, "Pillow's default pixel limit", "pillow_default"),
        )
        assert str(default_fallback) == (
            "Image exceeds the effective limit of 10 pixels "
            "(Pillow's default pixel limit). Pillow's hard limit is 20 pixels "
            "(twice its default limit). Downscale the image because Pillow rejects "
            "images above its hard limit."
        )

        limit_only = _translate_decompression_bomb_error(
            Image.DecompressionBombError("exceeds limit of 20 pixels"),
            None,
        )
        assert str(limit_only) == (
            "Image exceeds the effective limit of 10 pixels "
            "(Pillow's default pixel limit). Pillow's hard limit is 20 pixels "
            "(twice its default limit). Downscale the image because Pillow rejects "
            "images above its hard limit."
        )

        generic = _translate_decompression_bomb_error(
            Image.DecompressionBombError("unexpected wording"),
            None,
        )
        assert str(generic) == "Image exceeds Pillow's pixel limit; downscale the image."

        generic_with_pixels = _translate_decompression_bomb_error(
            Image.DecompressionBombError("Image size (24 pixels) exceeds something"),
            None,
        )
        assert str(generic_with_pixels) == (
            "Image has 24 pixels, exceeding Pillow's pixel limit; downscale the image."
        )

    def test_decompression_bomb_warning_translation_branches(self):
        warning_message = (
            "Image size (12 pixels) exceeds limit of 10 pixels, "
            "could be decompression bomb DOS attack."
        )
        default_warning = _translate_decompression_bomb_error(
            Image.DecompressionBombWarning(warning_message),
            _PixelLimit(10, "Pillow's default pixel limit", "pillow_default"),
        )
        assert isinstance(default_warning, ImageLimitError)
        assert str(default_warning) == (
            "Image has 12 pixels, exceeding the effective limit of 10 pixels "
            "(Pillow's default pixel limit). Downscale the image, or pass "
            "--allow-large-images to accept images in Pillow's warning band "
            "up to 20 pixels (twice the default limit)."
        )
        assert "DOS attack" not in str(default_warning)

        explicit_pixels = _translate_decompression_bomb_error(
            Image.DecompressionBombWarning(warning_message),
            _PixelLimit(10, "--max-pixels", "max_pixels", pillow_default_limit=10),
        )
        assert str(explicit_pixels) == (
            "Image has 12 pixels, exceeding the effective limit of 10 pixels (--max-pixels). "
            "Downscale the image, or raise the --max-pixels budget and pass "
            "--allow-large-images to accept images in Pillow's warning band up to 20 pixels "
            "(twice the default limit)."
        )

        explicit_memory = _translate_decompression_bomb_error(
            Image.DecompressionBombWarning(
                "Image size (262656 pixels) exceeds limit of 524288 pixels, "
                "could be decompression bomb DOS attack."
            ),
            _PixelLimit(
                limit=262144,
                source="--max-memory-mb 1 MB (derived 262144 pixels at 4 bytes per pixel)",
                kind="max_memory_mb",
                pillow_default_limit=262144,
            ),
        )
        assert str(explicit_memory) == (
            "Image has 262656 pixels, exceeding the effective limit of 262144 pixels "
            "(--max-memory-mb 1 MB (derived 262144 pixels at 4 bytes per pixel)). "
            "Downscale the image, or raise the --max-memory-mb budget and pass "
            "--allow-large-images to accept images in Pillow's warning band up to "
            "524288 pixels (twice the default limit)."
        )

        generic = _translate_decompression_bomb_error(
            Image.DecompressionBombWarning(warning_message),
            None,
        )
        assert str(generic) == (
            "Image has 12 pixels, exceeding Pillow's pixel limit; downscale the image."
        )
        assert "--allow-large-images" not in str(generic)

        generic_without_pixels = _translate_decompression_bomb_error(
            Image.DecompressionBombWarning("unexpected wording"),
            None,
        )
        assert str(generic_without_pixels) == (
            "Image exceeds Pillow's pixel limit; downscale the image."
        )

    @pytest.mark.parametrize(
        ("pixels", "pixel_limit", "expected"),
        [
            (
                None,
                _PixelLimit(10, "Pillow's default pixel limit", "pillow_default"),
                "Image exceeds the effective limit of 10 pixels "
                "(Pillow's default pixel limit). Downscale the image, or pass "
                "--allow-large-images to accept images in Pillow's warning band "
                "up to 20 pixels (twice the default limit).",
            ),
            (
                12,
                _PixelLimit(11, "--max-pixels", "max_pixels"),
                "Image has 12 pixels, exceeding the effective limit of 11 pixels "
                "(--max-pixels). Downscale the image or raise the --max-pixels budget.",
            ),
            (
                262656,
                _PixelLimit(
                    262144,
                    "--max-memory-mb 1 MB (derived 262144 pixels at 4 bytes per pixel)",
                    "max_memory_mb",
                ),
                "Image has 262656 pixels, exceeding the effective limit of 262144 pixels "
                "(--max-memory-mb 1 MB (derived 262144 pixels at 4 bytes per pixel)). "
                "Downscale the image or raise the --max-memory-mb budget.",
            ),
            (
                24,
                _PixelLimit(
                    20,
                    "Pillow's hard limit, twice its default limit",
                    "pillow_hard",
                ),
                "Image has 24 pixels, exceeding the effective limit of 20 pixels "
                "(Pillow's hard limit, twice its default limit). Downscale the image "
                "because Pillow rejects images above its hard limit.",
            ),
            (
                12,
                _PixelLimit(10, "--max-pixels", "max_pixels", pillow_default_limit=10),
                "Image has 12 pixels, exceeding the effective limit of 10 pixels "
                "(--max-pixels). Downscale the image, or raise the --max-pixels budget "
                "and pass --allow-large-images to accept images in Pillow's warning band "
                "up to 20 pixels (twice the default limit).",
            ),
            (
                12,
                _PixelLimit(5, "--max-pixels", "max_pixels", pillow_default_limit=10),
                "Image has 12 pixels, exceeding the effective limit of 5 pixels "
                "(--max-pixels). Downscale the image, or raise the --max-pixels budget "
                "and pass --allow-large-images to accept images in Pillow's warning band "
                "up to 20 pixels (twice the default limit).",
            ),
            (
                8,
                _PixelLimit(5, "--max-pixels", "max_pixels", pillow_default_limit=10),
                "Image has 8 pixels, exceeding the effective limit of 5 pixels "
                "(--max-pixels). Downscale the image or raise the --max-pixels budget.",
            ),
            (
                24,
                _PixelLimit(5, "--max-pixels", "max_pixels", pillow_default_limit=10),
                "Image has 24 pixels, exceeding the effective limit of 5 pixels "
                "(--max-pixels). Downscale the image or raise the --max-pixels budget.",
            ),
            (
                None,
                _PixelLimit(5, "--max-pixels", "max_pixels", pillow_default_limit=10),
                "Image exceeds the effective limit of 5 pixels (--max-pixels). "
                "Downscale the image or raise the --max-pixels budget.",
            ),
            (
                262656,
                _PixelLimit(
                    262144,
                    "--max-memory-mb 1 MB (derived 262144 pixels at 4 bytes per pixel)",
                    "max_memory_mb",
                    pillow_default_limit=262144,
                ),
                "Image has 262656 pixels, exceeding the effective limit of 262144 pixels "
                "(--max-memory-mb 1 MB (derived 262144 pixels at 4 bytes per pixel)). "
                "Downscale the image, or raise the --max-memory-mb budget and pass "
                "--allow-large-images to accept images in Pillow's warning band up to "
                "524288 pixels (twice the default limit).",
            ),
        ],
    )
    def test_image_limit_error_messages(self, pixels, pixel_limit, expected):
        error = _image_limit_error(pixels, pixel_limit)
        assert isinstance(error, ImageLimitError)
        assert str(error) == expected

    def test_budget_option_rejects_unknown_kind(self):
        with pytest.raises(ValueError, match="Unsupported pixel limit kind: unknown"):
            analyzer_module._budget_option("unknown")


class TestWebPPreOpenLimit:
    @staticmethod
    def _save_webp(path, size, *, variant):
        """Save a Pillow-encoded WebP variant for parser and limit tests."""
        first = Image.new("RGB", size, color=(18, 52, 86))
        if variant == "lossy":
            first.save(path, format="WEBP", lossless=False)
        elif variant == "lossless":
            first.save(path, format="WEBP", lossless=True)
        else:
            second = Image.new("RGB", size, color=(200, 30, 40))
            first.save(path, format="WEBP", save_all=True, append_images=[second])
        return path

    @pytest.mark.parametrize(
        ("variant", "expected_chunk"),
        [
            ("lossy", b"VP8 "),
            ("lossless", b"VP8L"),
            ("animated", b"VP8X"),
        ],
    )
    def test_parse_webp_dimensions_matches_pillow(self, tmp_path, variant, expected_chunk):
        path = self._save_webp(tmp_path / f"{variant}.webp", (13, 7), variant=variant)
        data = path.read_bytes()
        assert data[12:16] == expected_chunk
        with Image.open(path) as image:
            assert _parse_webp_dimensions(data[:30]) == image.size
        assert _parse_webp_dimensions(data[:30]) == (13, 7)

    @pytest.mark.parametrize(
        "header",
        [
            pytest.param(b"RIFF\x00\x00\x00\x00WEBP", id="short buffer"),
            pytest.param(b"\x89PNG\r\n\x1a\n" + b"\x00" * 22, id="png magic"),
            pytest.param(b"RIFF\x00\x00\x00\x00WAVE" + b"\x00" * 18, id="non-webp riff"),
            pytest.param(_webp_riff_header(b"ABCD", b"\x00" * 10), id="unknown chunk"),
            pytest.param(
                _webp_vp8_header(4, 3, start_code=b"\x00\x00\x00"),
                id="vp8 wrong start code",
            ),
            pytest.param(_webp_vp8_header(4, 3)[:29], id="short vp8"),
            pytest.param(_webp_vp8x_header(4, 3)[:29], id="short vp8x"),
            pytest.param(_webp_vp8l_header(4, 3)[:24], id="short vp8l"),
            pytest.param(_webp_vp8l_header(4, 3, signature=0x00), id="vp8l bad signature"),
            pytest.param(_webp_vp8_header(0, 3), id="vp8 zero width"),
            pytest.param(_webp_vp8_header(3, 0), id="vp8 zero height"),
        ],
    )
    def test_parse_webp_dimensions_rejects_malformed_headers(self, header):
        assert _parse_webp_dimensions(header) is None

    def test_webp_pre_open_rejects_over_budget_before_image_open(
        self, analyzer, tmp_path, monkeypatch, caplog
    ):
        path = tmp_path / "disguised.png"
        path.write_bytes(_webp_vp8x_header(4000, 4000))
        open_calls = []

        def record_open(*args, **kwargs):
            open_calls.append(args)
            raise AssertionError("Image.open must not run for an over-budget WebP")

        monkeypatch.setattr(Image, "open", record_open)
        expected = (
            "Image has 16000000 pixels, exceeding the effective limit of 262144 pixels "
            "(--max-memory-mb 1 MB (derived 262144 pixels at 4 bytes per pixel)). "
            "Downscale the image or raise the --max-memory-mb budget."
        )
        with caplog.at_level(logging.ERROR):
            assert analyzer.analyze_image(path, max_memory_mb=1) is None
        assert open_calls == []
        assert expected in caplog.text
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(path, max_memory_mb=1, _raise_errors=True)
        assert str(excinfo.value) == expected
        assert open_calls == []

    def test_webp_warning_band_rejected_before_image_open(
        self, analyzer, tmp_path, monkeypatch, caplog
    ):
        path = tmp_path / "warning.webp"
        Image.new("RGB", (4, 3), color=(255, 0, 0)).save(path, format="WEBP", lossless=True)
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        open_calls = []

        def record_open(*args, **kwargs):
            open_calls.append(args)
            raise AssertionError("Image.open must not run for a rejected warning-band WebP")

        monkeypatch.setattr(Image, "open", record_open)
        expected = (
            "Image has 12 pixels, exceeding the effective limit of 10 pixels "
            "(Pillow's default pixel limit). Downscale the image, or pass "
            "--allow-large-images to accept images in Pillow's warning band "
            "up to 20 pixels (twice the default limit)."
        )
        with caplog.at_level(logging.ERROR):
            assert analyzer.analyze_image(path) is None
        assert open_calls == []
        assert expected in caplog.text
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(path, _raise_errors=True)
        assert str(excinfo.value) == expected
        assert open_calls == []
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_webp_above_hard_limit_defers_to_pillow(self, analyzer, tmp_path, monkeypatch):
        path = tmp_path / "huge.webp"
        Image.new("RGB", (6, 4), color=(255, 0, 0)).save(path, format="WEBP", lossless=True)
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        open_calls = []
        real_open = Image.open

        def record_open(*args, **kwargs):
            open_calls.append(args)
            return real_open(*args, **kwargs)

        monkeypatch.setattr(Image, "open", record_open)
        expected = (
            "Image has 24 pixels, exceeding the effective limit of 10 pixels "
            "(Pillow's default pixel limit). Pillow's hard limit is 20 pixels "
            "(twice its default limit). Downscale the image because Pillow rejects "
            "images above its hard limit."
        )
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(path, _raise_errors=True)
        assert str(excinfo.value) == expected
        assert len(open_calls) == 1
        assert "DOS attack" not in str(excinfo.value)
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_webp_explicit_budget_above_hard_limit_defers_to_pillow(
        self, analyzer, tmp_path, monkeypatch
    ):
        path = tmp_path / "huge.webp"
        Image.new("RGB", (6, 4), color=(255, 0, 0)).save(path, format="WEBP", lossless=True)
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        expected = (
            "Image has 24 pixels, exceeding the effective limit of 5 pixels (--max-pixels). "
            "Pillow's hard limit is 20 pixels (twice its default limit). "
            "Downscale the image or raise the --max-pixels budget; images above Pillow's "
            "hard limit still require downscaling even if the budget is raised."
        )
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(path, max_pixels=5, _raise_errors=True)
        assert str(excinfo.value) == expected
        assert "DOS attack" not in str(excinfo.value)
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_webp_pre_open_applies_when_pillow_ceiling_disabled(
        self, analyzer, tmp_path, monkeypatch
    ):
        path = tmp_path / "small.webp"
        Image.new("RGB", (4, 3), color=(255, 0, 0)).save(path, format="WEBP", lossless=True)
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", None)
        open_calls = []

        def record_open(*args, **kwargs):
            open_calls.append(args)
            raise AssertionError("Image.open must not run for an over-budget WebP")

        monkeypatch.setattr(Image, "open", record_open)
        expected = (
            "Image has 12 pixels, exceeding the effective limit of 10 pixels "
            "(--max-pixels). Downscale the image or raise the --max-pixels budget."
        )
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(path, max_pixels=10, _raise_errors=True)
        assert str(excinfo.value) == expected
        assert open_calls == []
        assert Image.MAX_IMAGE_PIXELS is None

    def test_allow_large_images_accepts_warning_band_webp(self, analyzer, tmp_path, monkeypatch):
        path = tmp_path / "warning.webp"
        Image.new("RGB", (4, 3), color=(255, 0, 0)).save(path, format="WEBP", lossless=True)
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        result = analyzer.analyze_image(path, allow_large_images=True)
        assert result is not None
        assert result.dimensions == (4, 3)
        assert result.run_configuration.allow_large_images is True
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_truncated_webp_header_falls_through_to_image_open(
        self, analyzer, tmp_path, monkeypatch, caplog
    ):
        path = tmp_path / "truncated.webp"
        path.write_bytes(b"RIFF\x00\x00\x00\x00WEBP" + b"VP8X" + b"\x00\x00\x00\x00")
        open_calls = []
        real_open = Image.open

        def record_open(*args, **kwargs):
            open_calls.append(args)
            return real_open(*args, **kwargs)

        monkeypatch.setattr(Image, "open", record_open)
        with caplog.at_level(logging.ERROR):
            assert analyzer.analyze_image(path) is None
        assert len(open_calls) == 1
        assert "Error opening" in caplog.text
        assert "effective limit" not in caplog.text
        with pytest.raises(OSError) as excinfo:
            analyzer.analyze_image(path, _raise_errors=True)
        assert not isinstance(excinfo.value, ImageLimitError)


class TestResourceBudgets:
    @staticmethod
    def _three_color_image(tmp_path):
        path = tmp_path / "three.png"
        image = Image.new("RGB", (3, 1))
        image.putpixel((0, 0), (255, 0, 0))
        image.putpixel((1, 0), (0, 255, 0))
        image.putpixel((2, 0), (0, 0, 255))
        image.save(path)
        return path

    def test_effective_pixel_limit_uses_pillow_default_or_hard_ceiling(self, monkeypatch):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        assert _effective_pixel_limit(None, None) == _PixelLimit(
            limit=10, source="Pillow's default pixel limit", kind="pillow_default"
        )
        assert _effective_pixel_limit(None, None, True) == _PixelLimit(
            limit=20,
            source="Pillow's hard limit, twice its default limit",
            kind="pillow_hard",
        )

    def test_effective_pixel_limit_takes_smallest_candidate_and_records_source(self, monkeypatch):
        memory = _PixelLimit(
            limit=262144,
            source="--max-memory-mb 1 MB (derived 262144 pixels at 4 bytes per pixel)",
            kind="max_memory_mb",
        )
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", None)
        assert _effective_pixel_limit(None, None) is None
        assert _effective_pixel_limit(100, None) == _PixelLimit(
            limit=100, source="--max-pixels", kind="max_pixels"
        )
        assert _effective_pixel_limit(None, 1) == memory
        assert _effective_pixel_limit(100, 1) == _PixelLimit(
            limit=100, source="--max-pixels", kind="max_pixels"
        )
        assert _effective_pixel_limit(1_000_000, 1) == memory

        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        assert _effective_pixel_limit(100, None) == _PixelLimit(
            limit=10, source="Pillow's default pixel limit", kind="pillow_default"
        )
        assert _effective_pixel_limit(5, None) == _PixelLimit(
            limit=5, source="--max-pixels", kind="max_pixels", pillow_default_limit=10
        )
        # The Pillow ceiling is tighter than the one-MiB memory cap.
        assert _effective_pixel_limit(None, 1) == _PixelLimit(
            limit=10, source="Pillow's default pixel limit", kind="pillow_default"
        )

    def test_effective_pixel_limit_prefers_explicit_budget_on_ties(self, monkeypatch):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        assert _effective_pixel_limit(10, None) == _PixelLimit(
            limit=10,
            source="--max-pixels",
            kind="max_pixels",
            pillow_default_limit=10,
        )
        assert _effective_pixel_limit(20, None, True) == _PixelLimit(
            limit=20, source="--max-pixels", kind="max_pixels"
        )
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 262144)
        assert _effective_pixel_limit(None, 1) == _PixelLimit(
            limit=262144,
            source="--max-memory-mb 1 MB (derived 262144 pixels at 4 bytes per pixel)",
            kind="max_memory_mb",
            pillow_default_limit=262144,
        )
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10_000_000)
        assert _effective_pixel_limit(262144, 1) == _PixelLimit(
            limit=262144,
            source="--max-pixels",
            kind="max_pixels",
            pillow_default_limit=10_000_000,
        )

    def test_effective_pixel_limit_with_allow_large_images_and_budgets(self, monkeypatch):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        assert _effective_pixel_limit(None, None, True) == _PixelLimit(
            limit=20,
            source="Pillow's hard limit, twice its default limit",
            kind="pillow_hard",
        )
        assert _effective_pixel_limit(100, None, True) == _PixelLimit(
            limit=20,
            source="Pillow's hard limit, twice its default limit",
            kind="pillow_hard",
        )
        assert _effective_pixel_limit(10, None, True) == _PixelLimit(
            limit=10, source="--max-pixels", kind="max_pixels"
        )
        assert _effective_pixel_limit(15, None, True) == _PixelLimit(
            limit=15, source="--max-pixels", kind="max_pixels"
        )
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", None)
        assert _effective_pixel_limit(None, None, True) is None

    def test_image_above_current_pillow_limit_fails_when_budget_is_looser(
        self, analyzer, red_image, monkeypatch, caplog
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        expected = (
            "Image has 100 pixels, exceeding the effective limit of 10 pixels "
            "(Pillow's default pixel limit). Pillow's hard limit is 20 pixels "
            "(twice its default limit). Downscale the image because Pillow rejects "
            "images above its hard limit."
        )
        with caplog.at_level(logging.ERROR):
            assert analyzer.analyze_image(red_image, max_pixels=1000) is None
        assert expected in caplog.text
        with pytest.raises(ImageLimitError) as excinfo:
            analyzer.analyze_image(red_image, max_pixels=1000, _raise_errors=True)
        assert str(excinfo.value) == expected
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_open_lock_released_after_failure(self, analyzer, red_image, monkeypatch):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        assert analyzer.analyze_image(red_image) is None
        assert not _IMAGE_OPEN_LOCK.locked()

    def test_pixel_budget_rejection_happens_before_decode(self, analyzer, red_image, monkeypatch):
        convert_calls = []

        def record_convert(image, input_profile):
            convert_calls.append(input_profile)
            raise AssertionError("convert_image_to_srgb must not run")

        monkeypatch.setattr(analyzer_module, "convert_image_to_srgb", record_convert)
        assert analyzer.analyze_image(red_image, max_pixels=50) is None
        with pytest.raises(ImageLimitError, match="--max-pixels"):
            analyzer.analyze_image(red_image, max_pixels=50, _raise_errors=True)
        assert convert_calls == []

    def test_pixel_budget_is_inclusive(self, analyzer, tmp_path):
        path = tmp_path / "ten.png"
        Image.new("RGB", (10, 10), color=(255, 0, 0)).save(path)
        result = analyzer.analyze_image(path, max_pixels=100)
        assert result is not None
        assert result.run_configuration.max_pixels == 100
        assert analyzer.analyze_image(path, max_pixels=99) is None

    def test_memory_budget_derives_pixel_cap(self, analyzer, tmp_path):
        # One MiB at four bytes per pixel allows 262144 pixels
        allowed = tmp_path / "allowed.png"
        Image.new("RGB", (512, 512), color=(0, 0, 255)).save(allowed)
        assert analyzer.analyze_image(allowed, max_memory_mb=1) is not None
        too_large = tmp_path / "too_large.png"
        Image.new("RGB", (513, 512), color=(0, 0, 255)).save(too_large)
        assert analyzer.analyze_image(too_large, max_memory_mb=1) is None

    def test_tighter_budget_wins_when_both_are_set(self, analyzer, tmp_path):
        small = tmp_path / "small.png"
        Image.new("RGB", (10, 10), color=(255, 0, 0)).save(small)
        # The pixel cap (50) is tighter than the one-MiB memory cap.
        assert analyzer.analyze_image(small, max_pixels=50, max_memory_mb=1) is None
        # On a 513x512 image the pixel cap is looser than the memory cap.
        large = tmp_path / "large.png"
        Image.new("RGB", (513, 512), color=(0, 0, 255)).save(large)
        assert analyzer.analyze_image(large, max_pixels=1_000_000, max_memory_mb=1) is None
        assert analyzer.analyze_image(large, max_pixels=1_000_000, max_memory_mb=2) is not None

    def test_global_pixel_limit_remains_unchanged_across_success_failure_and_exceptions(
        self, analyzer, red_image, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100000)
        observed_open = []
        observed_convert = []
        real_open = Image.open
        real_convert = analyzer_module.convert_image_to_srgb

        def wrapped_open(*args, **kwargs):
            observed_open.append(Image.MAX_IMAGE_PIXELS)
            return real_open(*args, **kwargs)

        def wrapped_convert(*args, **kwargs):
            observed_convert.append(Image.MAX_IMAGE_PIXELS)
            return real_convert(*args, **kwargs)

        monkeypatch.setattr(Image, "open", wrapped_open)
        monkeypatch.setattr(analyzer_module, "convert_image_to_srgb", wrapped_convert)
        assert analyzer.analyze_image(red_image, max_pixels=1000) is not None
        assert analyzer.analyze_image(red_image, max_pixels=50) is None
        with pytest.raises(ImageLimitError):
            analyzer.analyze_image(red_image, max_pixels=50, _raise_errors=True)
        corrupt = tmp_path / "corrupt.png"
        corrupt.write_bytes(b"not actually an image")
        assert analyzer.analyze_image(corrupt) is None
        assert observed_open
        assert observed_convert
        assert set(observed_open) == {100000}
        assert set(observed_convert) == {100000}
        assert Image.MAX_IMAGE_PIXELS == 100000
        assert not _IMAGE_OPEN_LOCK.locked()

    def test_open_lock_wraps_only_header_read_and_max_pixels_stays_unchanged(
        self, analyzer, red_image, monkeypatch
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100000)
        open_states = []
        convert_states = []
        real_open = Image.open
        real_convert = analyzer_module.convert_image_to_srgb

        def wrapped_open(*args, **kwargs):
            open_states.append((_IMAGE_OPEN_LOCK.locked(), Image.MAX_IMAGE_PIXELS))
            return real_open(*args, **kwargs)

        def wrapped_convert(*args, **kwargs):
            convert_states.append((_IMAGE_OPEN_LOCK.locked(), Image.MAX_IMAGE_PIXELS))
            return real_convert(*args, **kwargs)

        monkeypatch.setattr(Image, "open", wrapped_open)
        monkeypatch.setattr(analyzer_module, "convert_image_to_srgb", wrapped_convert)
        assert analyzer.analyze_image(red_image) is not None
        assert open_states == [(True, 100000)]
        assert convert_states == [(False, 100000)]
        assert not _IMAGE_OPEN_LOCK.locked()
        assert Image.MAX_IMAGE_PIXELS == 100000

    def test_time_budget_succeeds_when_under_deadline(self, analyzer, red_image, monkeypatch):
        monkeypatch.setattr("color_analysis_tool.analyzer.time.monotonic", lambda: 0.0)
        result = analyzer.analyze_image(red_image, time_budget_seconds=1.5)
        assert result is not None
        assert result.run_configuration.time_budget_seconds == 1.5

    @pytest.mark.parametrize(
        ("budget", "expected"),
        [
            (1, "exceeded the time budget of 1 second"),
            (1.0, "exceeded the time budget of 1 second"),
            (1.5, "exceeded the time budget of 1.5 seconds"),
            (2.0, "exceeded the time budget of 2.0 seconds"),
        ],
    )
    def test_time_budget_message_grammar(
        self, analyzer, red_image, monkeypatch, caplog, budget, expected
    ):
        ticks = iter([0.0, 10.0])
        monkeypatch.setattr("color_analysis_tool.analyzer.time.monotonic", lambda: next(ticks))
        with caplog.at_level(logging.ERROR):
            assert analyzer.analyze_image(red_image, time_budget_seconds=budget) is None
        assert expected in caplog.text

    def test_time_budget_exceeded_after_open_returns_none(
        self, analyzer, red_image, monkeypatch, caplog
    ):
        ticks = iter([0.0, 10.0])
        monkeypatch.setattr("color_analysis_tool.analyzer.time.monotonic", lambda: next(ticks))
        extract_calls = []

        def record_extract(*args, **kwargs):
            extract_calls.append((args, kwargs))
            return [], None, None

        monkeypatch.setattr(analyzer_module, "_extract_entries", record_extract)
        with caplog.at_level(logging.ERROR):
            assert analyzer.analyze_image(red_image, time_budget_seconds=1) is None
        assert extract_calls == []
        assert "exceeded the time budget of 1 second" in caplog.text

    def test_time_budget_exceeded_after_open_raises_when_errors_requested(
        self, analyzer, red_image, monkeypatch
    ):
        ticks = iter([0.0, 10.0])
        monkeypatch.setattr("color_analysis_tool.analyzer.time.monotonic", lambda: next(ticks))
        with pytest.raises(TimeoutError, match="exceeded the time budget"):
            analyzer.analyze_image(red_image, time_budget_seconds=1, _raise_errors=True)

    def test_time_budget_exceeded_after_visible_color_counting_returns_none(
        self, analyzer, tmp_path, monkeypatch, caplog
    ):
        path = self._three_color_image(tmp_path)
        ticks = iter([0.0, 0.5, 2.0])
        monkeypatch.setattr("color_analysis_tool.analyzer.time.monotonic", lambda: next(ticks))
        palette_calls = []
        real_extract_palette = analyzer_module.clustering.extract_palette

        def wrapped_extract_palette(*args, **kwargs):
            palette_calls.append(args)
            return real_extract_palette(*args, **kwargs)

        monkeypatch.setattr(analyzer_module.clustering, "extract_palette", wrapped_extract_palette)
        with caplog.at_level(logging.ERROR):
            assert analyzer.analyze_image(path, max_colors=2, time_budget_seconds=1) is None
        assert palette_calls == []
        assert "exceeded the time budget of 1 second" in caplog.text

    def test_time_budget_exceeded_after_visible_color_counting_legacy_returns_none(
        self, analyzer, red_image, monkeypatch, caplog
    ):
        ticks = iter([0.0, 0.5, 10.0])
        monkeypatch.setattr("color_analysis_tool.analyzer.time.monotonic", lambda: next(ticks))
        with caplog.at_level(logging.ERROR):
            assert (
                analyzer.analyze_image(red_image, extractor="legacy", time_budget_seconds=1) is None
            )
        assert "exceeded the time budget of 1 second" in caplog.text

    def test_time_budget_exceeded_after_clustering_returns_none(
        self, analyzer, tmp_path, monkeypatch, caplog
    ):
        path = self._three_color_image(tmp_path)
        ticks = iter([0.0, 0.5, 0.5, 2.0])
        monkeypatch.setattr("color_analysis_tool.analyzer.time.monotonic", lambda: next(ticks))
        palette_calls = []
        real_extract_palette = analyzer_module.clustering.extract_palette

        def wrapped_extract_palette(*args, **kwargs):
            palette_calls.append(args)
            return real_extract_palette(*args, **kwargs)

        monkeypatch.setattr(analyzer_module.clustering, "extract_palette", wrapped_extract_palette)
        with caplog.at_level(logging.ERROR):
            assert analyzer.analyze_image(path, max_colors=2, time_budget_seconds=1) is None
        assert len(palette_calls) == 1
        assert "exceeded the time budget of 1 second" in caplog.text

    def test_time_budget_exceeded_after_clustering_raises_when_errors_requested(
        self, analyzer, tmp_path, monkeypatch
    ):
        path = self._three_color_image(tmp_path)
        ticks = iter([0.0, 0.5, 0.5, 2.0])
        monkeypatch.setattr("color_analysis_tool.analyzer.time.monotonic", lambda: next(ticks))
        with pytest.raises(TimeoutError, match="exceeded the time budget"):
            analyzer.analyze_image(path, max_colors=2, time_budget_seconds=1, _raise_errors=True)

    def test_time_budget_exceeded_before_enrichment_returns_none(
        self, analyzer, red_image, monkeypatch, caplog
    ):
        # Ticks cover deadline creation, after open, after visible-color
        # counting, and the pre-enrichment check.
        ticks = iter([0.0, 0.5, 0.5, 10.0])
        monkeypatch.setattr("color_analysis_tool.analyzer.time.monotonic", lambda: next(ticks))
        with caplog.at_level(logging.ERROR):
            assert analyzer.analyze_image(red_image, time_budget_seconds=1) is None
        assert "exceeded the time budget of 1 second" in caplog.text

    def test_time_budget_exceeded_inside_color_loop_returns_none(
        self, analyzer, two_color_image, monkeypatch, caplog
    ):
        # Ticks cover deadline creation, after open, after counting, the
        # pre-enrichment check, the first color, and the second color.
        ticks = iter([0.0, 0.5, 0.5, 0.5, 0.5, 2.0])
        monkeypatch.setattr("color_analysis_tool.analyzer.time.monotonic", lambda: next(ticks))
        with caplog.at_level(logging.ERROR):
            assert analyzer.analyze_image(two_color_image, time_budget_seconds=1) is None
        assert "exceeded the time budget of 1 second" in caplog.text

    def test_time_budget_exceeded_after_color_loop_returns_none(
        self, analyzer, red_image, monkeypatch, caplog
    ):
        # Ticks cover deadline creation, after open, after counting, the
        # pre-enrichment check, the single color check, and the post-loop check.
        ticks = iter([0.0, 0.5, 0.5, 0.5, 0.5, 2.0])
        monkeypatch.setattr("color_analysis_tool.analyzer.time.monotonic", lambda: next(ticks))
        with caplog.at_level(logging.ERROR):
            assert analyzer.analyze_image(red_image, time_budget_seconds=1) is None
        assert "exceeded the time budget of 1 second" in caplog.text

    def test_time_budget_exceeded_after_color_loop_raises_when_errors_requested(
        self, analyzer, red_image, monkeypatch
    ):
        ticks = iter([0.0, 0.5, 0.5, 0.5, 0.5, 2.0])
        monkeypatch.setattr("color_analysis_tool.analyzer.time.monotonic", lambda: next(ticks))
        with pytest.raises(TimeoutError, match="exceeded the time budget"):
            analyzer.analyze_image(red_image, time_budget_seconds=1, _raise_errors=True)


class TestUnboundedAnalysisCap:
    def test_shipped_analysis_color_limit_is_4096(self):
        assert analyzer_module.ANALYSIS_COLOR_LIMIT == 4096

    @staticmethod
    def _counted_image(path):
        # Six pixels: two colors tied at two pixels, two colors at one pixel
        pixels = [
            (200, 0, 0),
            (200, 0, 0),
            (0, 200, 0),
            (0, 200, 0),
            (0, 0, 200),
            (10, 20, 30),
        ]
        img = Image.new("RGB", (6, 1))
        for x, color in enumerate(pixels):
            img.putpixel((x, 0), color)
        img.save(path)
        return path

    @pytest.mark.parametrize("extractor", ["perceptual", "legacy"])
    def test_caps_unbounded_analysis_to_most_frequent_colors(
        self, analyzer, tmp_path, monkeypatch, extractor
    ):
        monkeypatch.setattr("color_analysis_tool.analyzer.ANALYSIS_COLOR_LIMIT", 2)
        path = self._counted_image(tmp_path / "counted.png")
        calls = []
        real_contrast = contrast_report

        def counting_contrast(rgb, dominant):
            calls.append(rgb)
            return real_contrast(rgb, dominant)

        monkeypatch.setattr("color_analysis_tool.accessibility.contrast_report", counting_contrast)
        info = analyzer.analyze_image(path, extractor=extractor, max_colors=0)
        assert info is not None
        # Frequency descending, then RGB ascending for the tied pair
        assert [color.rgb for color in info.colors] == [(0, 200, 0), (200, 0, 0)]
        assert [color.weight for color in info.colors] == [33.33, 33.33]
        # Omitted colors still count in the denominator, so weights sum below 100
        assert sum(color.weight for color in info.colors) < 100
        assert info.dominant_color == (0, 200, 0)
        assert info.run_configuration.analysis_truncation == TruncationRecord(
            limit=2, original_count=4
        )
        # Enrichment only sees the capped colors: one contrast report per kept color
        assert sorted(calls) == [(0, 200, 0), (200, 0, 0)]

    @pytest.mark.parametrize("extractor", ["perceptual", "legacy"])
    def test_at_or_below_limit_has_no_analysis_truncation(
        self, analyzer, tmp_path, monkeypatch, extractor
    ):
        monkeypatch.setattr("color_analysis_tool.analyzer.ANALYSIS_COLOR_LIMIT", 4)
        path = self._counted_image(tmp_path / "counted.png")
        info = analyzer.analyze_image(path, extractor=extractor, max_colors=0)
        assert info is not None
        assert len(info.colors) == 4
        assert info.run_configuration.analysis_truncation is None

    def test_all_transparent_image_does_not_trigger_cap(
        self, analyzer, fully_transparent_image, monkeypatch
    ):
        monkeypatch.setattr("color_analysis_tool.analyzer.ANALYSIS_COLOR_LIMIT", 2)
        info = analyzer.analyze_image(fully_transparent_image, max_colors=0)
        assert info is not None
        assert info.colors == []
        assert info.dominant_color is None
        assert info.run_configuration.analysis_truncation is None


class TestAutoPalette:
    def test_auto_bounds_high_color_image(self, analyzer, high_color_image):
        # 1024 unique colors exceeds the 256 threshold: auto must bound it
        result = analyzer.analyze_image(high_color_image)
        assert result is not None
        assert len(result.colors) <= 32
        assert result.dominant_color is not None

    def test_auto_preserves_low_color_image(self, analyzer, two_color_image):
        # Under the threshold, auto analyzes every unique color faithfully
        result = analyzer.analyze_image(two_color_image)
        assert len(result.colors) == 2
        assert abs(sum(c.weight for c in result.colors) - 100.0) < 0.1

    def test_zero_disables_palette_reduction(self, analyzer, high_color_image):
        # 0 is the explicit opt-out: unbounded palette
        result = analyzer.analyze_image(high_color_image, max_colors=0)
        assert len(result.colors) == 1024

    def test_invalid_string_raises(self, analyzer, red_image):
        with pytest.raises(ValueError, match="max_colors"):
            analyzer.analyze_image(red_image, max_colors="lots")

    def test_auto_threshold_boundary(self, analyzer, tmp_path):
        # Exactly 256 unique colors are kept faithful; 257 triggers the bound
        img = Image.new("RGB", (16, 16))
        for i in range(256):
            img.putpixel((i % 16, i // 16), (i, 0, 0))
        path = tmp_path / "exactly_256.png"
        img.save(path)
        result = analyzer.analyze_image(path)
        assert len(result.colors) == 256

        img_over = Image.new("RGB", (16, 17))
        for i in range(256):
            img_over.putpixel((i % 16, i // 16), (i, 0, 0))
        for x in range(16):
            img_over.putpixel((x, 16), (255, 255, 255))
        path_over = tmp_path / "over_256.png"
        img_over.save(path_over)
        result_over = analyzer.analyze_image(path_over)
        assert len(result_over.colors) <= 32


class TestExtractors:
    def test_default_extractor_is_perceptual(self, analyzer, red_image):
        result = analyzer.analyze_image(red_image)
        assert result.colors[0].rgb == (255, 0, 0)
        assert result.colors[0].weight == 100.0

    def test_perceptual_matches_legacy_on_low_color_image(self, analyzer, two_color_image):
        # Under the auto threshold both engines report the same exact weights
        perceptual = analyzer.analyze_image(two_color_image)
        legacy = analyzer.analyze_image(two_color_image, extractor="legacy")
        assert {c.rgb: c.weight for c in perceptual.colors} == {
            c.rgb: c.weight for c in legacy.colors
        }

    def test_perceptual_bounds_high_color_image(self, analyzer, high_color_image):
        # 1024 unique colors: the perceptual engine returns a bounded palette
        result = analyzer.analyze_image(high_color_image)
        assert result is not None
        assert 1 <= len(result.colors) <= 32
        assert result.dominant_color is not None

    def test_perceptual_is_deterministic(self, analyzer, high_color_image):
        first = analyzer.analyze_image(high_color_image)
        second = analyzer.analyze_image(high_color_image)
        assert [c.rgb for c in first.colors] == [c.rgb for c in second.colors]
        assert [c.weight for c in first.colors] == [c.weight for c in second.colors]

    def test_perceptual_weights_sum_to_100(self, analyzer, high_color_image):
        result = analyzer.analyze_image(high_color_image)
        assert abs(sum(c.weight for c in result.colors) - 100.0) < 0.5

    def test_dominant_is_heaviest_cluster(self, analyzer, tmp_path):
        # 80% green, 20% red: green must win regardless of clustering
        img = Image.new("RGB", (10, 10), color=(255, 0, 0))
        for y in range(10):
            for x in range(2, 10):
                img.putpixel((x, y), (0, 255, 0))
        path = tmp_path / "dominant.png"
        img.save(path)
        result = analyzer.analyze_image(path)
        assert result.dominant_color == (0, 255, 0)

    def test_perceptual_max_colors_respected(self, analyzer, high_color_image):
        result = analyzer.analyze_image(high_color_image, max_colors=8)
        assert 1 <= len(result.colors) <= 8

    def test_legacy_extractor_keeps_v1_palette(self, analyzer, high_color_image):
        # v1 auto behavior: median-cut quantization to 32 colors
        result = analyzer.analyze_image(high_color_image, extractor="legacy")
        assert result is not None
        assert len(result.colors) <= 32

    def test_legacy_zero_disables_quantization(self, analyzer, high_color_image):
        result = analyzer.analyze_image(high_color_image, extractor="legacy", max_colors=0)
        assert len(result.colors) == 1024

    def test_invalid_extractor_raises(self, analyzer, red_image):
        with pytest.raises(ValueError, match="extractor"):
            analyzer.analyze_image(red_image, extractor="magic")

    def test_invalid_harmony_engine_raises(self, analyzer, red_image):
        with pytest.raises(ValueError, match="harmony_engine"):
            analyzer.analyze_image(red_image, harmony_engine="magic")

    def test_harmony_engine_oklch_default(self, analyzer, red_image):
        result = analyzer.analyze_image(red_image)
        harmonies = result.colors[0].harmonies
        assert set(harmonies.keys()) == {"complementary", "analogous", "triadic", "tetradic"}
        comp = harmonies["complementary"][0]
        assert all(0 <= v <= 255 for v in comp)

    def test_harmony_engine_hsv_legacy(self, analyzer, red_image):
        result = analyzer.analyze_image(red_image, harmony_engine="hsv_legacy")
        assert result.colors[0].harmonies["complementary"] == [(0, 255, 255)]

    def test_custom_cmyk_profile_is_recorded(self, analyzer, red_image):
        result = analyzer.analyze_image(
            red_image,
            cmyk_profile=bundled_profile_path(),
        )
        assert result.cmyk_profile == ProfileRecord(
            "ISOcoated_v2_eci.icc", "explicit", bundled_profile_digest()
        )

    def test_custom_cmyk_profile_is_read_once(self, analyzer, red_image, tmp_path, monkeypatch):
        from color_analysis_tool.color_spaces import converter

        profile = tmp_path / "press.icc"
        profile_bytes = bundled_profile_bytes()
        profile.write_bytes(profile_bytes)
        real_read = converter._read_profile_bytes
        reads = []

        def counting_read(path):
            reads.append(path)
            return real_read(path)

        monkeypatch.setattr(converter, "_read_profile_bytes", counting_read)
        result = analyzer.analyze_image(red_image, cmyk_profile=profile)

        assert len(reads) == 1
        assert result.cmyk_profile == ProfileRecord(
            "press.icc", "explicit", sha256_bytes(profile_bytes)
        )

    def test_same_content_profiles_share_sha256_identity(self, analyzer, red_image, tmp_path):
        first = tmp_path / "one" / "ISOcoated_v2_eci.icc"
        second = tmp_path / "two" / "ISOcoated_v2_eci.icc"
        first.parent.mkdir()
        second.parent.mkdir()
        profile_data = bundled_profile_bytes()
        first.write_bytes(profile_data)
        second.write_bytes(profile_data)
        first_result = analyzer.analyze_image(red_image, cmyk_profile=first)
        second_result = analyzer.analyze_image(red_image, cmyk_profile=second)
        expected = ProfileRecord("ISOcoated_v2_eci.icc", "explicit", sha256_bytes(profile_data))
        assert first_result.cmyk_profile == expected
        assert second_result.cmyk_profile == expected

    def test_same_basename_different_content_keeps_distinct_sha256(self, tmp_path):
        first = tmp_path / "one" / "profile.icc"
        second = tmp_path / "two" / "profile.icc"
        first.parent.mkdir()
        second.parent.mkdir()
        first.write_bytes(b"first profile bytes")
        second.write_bytes(b"second profile bytes")
        first_record = cmyk_profile_record(profile=first)
        second_record = cmyk_profile_record(profile=second)
        assert first_record.display_name == "profile.icc"
        assert second_record.display_name == "profile.icc"
        assert first_record.sha256 != second_record.sha256
        assert first_record.sha256 == sha256_bytes(b"first profile bytes")
        assert second_record.sha256 == sha256_bytes(b"second profile bytes")

    def test_cmyk_method_device_naive(self, analyzer, red_image):
        result = analyzer.analyze_image(red_image, cmyk_method="device_naive")
        assert result.colors[0].cmyk == (0, 100, 100, 0)
        assert result.cmyk_profile == ProfileRecord(
            "device_naive formula, no ICC profile", "assumed", None
        )

    def test_device_naive_label_ignores_custom_profile(self, analyzer, red_image):
        result = analyzer.analyze_image(
            red_image,
            cmyk_method="device_naive",
            cmyk_profile=bundled_profile_path(),
        )
        assert result.cmyk_profile == ProfileRecord(
            "device_naive formula, no ICC profile", "assumed", None
        )

    def test_cmyk_method_default_is_icc(self, analyzer, red_image):
        result = analyzer.analyze_image(red_image)
        assert result.colors[0].cmyk == ColorConverter.rgb_to_cmyk(255, 0, 0)

    def test_invalid_cmyk_method_raises(self, analyzer, red_image):
        with pytest.raises(ValueError, match="cmyk_method"):
            analyzer.analyze_image(red_image, cmyk_method="magic")


class TestBehaviorLocks:
    def test_dominant_tie_breaks_deterministically(self, analyzer, tmp_path):
        # Four equal quadrants: the dominant color is deterministic
        img = Image.new("RGB", (10, 10), (255, 255, 255))
        for y in range(5):
            for x in range(5, 10):
                img.putpixel((x, y), (230, 57, 70))
        for y in range(5, 10):
            for x in range(5):
                img.putpixel((x, y), (42, 157, 143))
            for x in range(5, 10):
                img.putpixel((x, y), (58, 123, 213))
        path = tmp_path / "quadrants.png"
        img.save(path)
        first = analyzer.analyze_image(path)
        second = analyzer.analyze_image(path)
        assert first.dominant_color == second.dominant_color
        assert first.dominant_color == (42, 157, 143)

    def test_dominant_tie_break_independent_of_sort(self, analyzer, tmp_path):
        # Regression: on a weight tie, max() used to scan the criterion-
        # sorted list, so the dominant color changed with sort_by. It is
        # now resolved on the deterministic weight order before re-sorting.
        path = _make_two_color_image(tmp_path / "tie.png", (255, 0, 0), (0, 0, 255))
        for criterion in ("frequency", "hue", "saturation", "brightness"):
            result = analyzer.analyze_image(path, sort_by=criterion)
            assert result.dominant_color == (0, 0, 255)

    def test_tiff_image(self, analyzer, tmp_path):
        img = Image.new("RGB", (10, 10), color=(18, 52, 86))
        path = tmp_path / "photo.tiff"
        img.save(path)
        result = analyzer.analyze_image(path)
        assert result.dominant_color == (18, 52, 86)
        assert result.format == "TIFF"

    def test_webp_image(self, analyzer, tmp_path):
        img = Image.new("RGB", (10, 10), color=(18, 52, 86))
        path = tmp_path / "photo.webp"
        img.save(path, lossless=True)
        result = analyzer.analyze_image(path)
        assert result.dominant_color == (18, 52, 86)
        assert result.format == "WEBP"

    def test_batch_forwards_engines_to_every_output(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (5, 5), color=(255, 0, 0)).save(input_dir / "a.png")
        Image.new("RGB", (5, 5), color=(0, 255, 0)).save(input_dir / "b.png")

        output_dir = tmp_path / "output"
        analyzer.batch_process(
            input_dir,
            output_dir,
            output_format="json",
            extractor="legacy",
            harmony_engine="hsv_legacy",
            cmyk_profile=bundled_profile_path(),
        )
        for name in ("a", "b"):
            data = json.loads((output_dir / f"{name}.png_analysis.json").read_text())
            assert data["cmyk_profile"] == {
                "display_name": "ISOcoated_v2_eci.icc",
                "source": "explicit",
                "sha256": bundled_profile_digest(),
            }
            assert data["run_configuration"]["extractor"] == "legacy"
            assert data["run_configuration"]["harmony_engine"] == "hsv_legacy"
            # hsv_legacy harmony for red: cyan; for green: magenta
            assert data["colors"][0]["harmonies"]["complementary"] in (
                [[0, 255, 255]],
                [[255, 0, 255]],
            )


class TestBranchCoverageGaps:
    """Each test below takes the previously untaken exit of a decision point."""

    def test_legacy_probe_skips_transparent_pixels(self, analyzer, mixed_alpha_image):
        # The legacy auto probe counts unique visible colors; its
        # alpha <= 0 branch only fires when the probe walks a transparent
        # pixel, which opaque test images never do
        result = analyzer.analyze_image(mixed_alpha_image, extractor="legacy")
        assert result.dominant_color == (255, 0, 0)
        assert len(result.colors) == 1

    def test_batch_skips_unanalyzable_file(self, analyzer, tmp_path):
        # A corrupt image returns None from analyze_image inside a batch;
        # the batch must skip it and still process the rest
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (5, 5), color=(255, 0, 0)).save(input_dir / "ok.png")
        (input_dir / "corrupt.png").write_bytes(b"not actually an image")

        output_dir = tmp_path / "output"
        result = analyzer.batch_process(input_dir, output_dir)
        assert (output_dir / "ok.png_analysis.txt").exists()
        assert not (output_dir / "corrupt.png_analysis.txt").exists()
        assert result.total == 2
        assert result.succeeded == 1
        assert result.failed == (input_dir / "corrupt.png",)

    def test_txt_report_without_dominant_color(self, analyzer, fully_transparent_image, tmp_path):
        # A fully transparent image has no dominant color; the txt report
        # must omit the Dominant Color line rather than write garbage
        info = analyzer.analyze_image(fully_transparent_image)
        analyzer.save_analysis(tmp_path, info)
        content = (tmp_path / "transparent.png_analysis.txt").read_text()
        assert "Dominant Color" not in content
