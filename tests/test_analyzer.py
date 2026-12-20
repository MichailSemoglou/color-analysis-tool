"""Core image analysis tests using synthetic in-memory images."""

import json
import subprocess
import sys

import pytest
from PIL import Image

try:
    import pandas as pd
except ImportError:
    pd = None

from color_analysis_tool import (
    ProfileRecord,
)
from color_analysis_tool.analyzer import (
    ColorConverter,
    ColorInfo,
    ImageInfo,
)
from color_analysis_tool.color_spaces.converter import cmyk_profile_record

from .analyzer_support import (
    _make_two_color_image,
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

    def test_oversized_image_returns_none(self, analyzer, red_image, monkeypatch):
        # DecompressionBombError is not an OSError subclass; without an
        # explicit catch it would abort batch processing on the first
        # oversized image instead of skipping it
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        assert analyzer.analyze_image(red_image) is None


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
