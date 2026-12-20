"""Option and error-contract tests for ImageAnalyzer."""

import pytest

try:
    import pandas as pd
except ImportError:
    pd = None

from color_analysis_tool.analyzer import (
    ColorConverter,
)

from .helpers import (
    srgb_profile_bytes,
)


class TestSaveAnalysisValidation:
    @pytest.mark.parametrize("output_format", ["txt", "json", "css", "dataframe"])
    def test_invalid_sort_by_rejected_before_writing(
        self, analyzer, red_image, tmp_path, output_format
    ):
        info = analyzer.analyze_image(red_image)
        out = tmp_path / "out"
        with pytest.raises(ValueError, match="sort_by"):
            analyzer.save_analysis(out, info, sort_by="bogus", output_format=output_format)
        assert not out.exists()

    @pytest.mark.parametrize("bad_sort", [123, ["hue"], {"frequency"}])
    def test_non_string_sort_by_rejected(self, analyzer, red_image, tmp_path, bad_sort):
        info = analyzer.analyze_image(red_image)
        out = tmp_path / "out"
        with pytest.raises(ValueError, match="sort_by"):
            analyzer.save_analysis(out, info, sort_by=bad_sort)
        assert not out.exists()


class TestErrorContracts:
    def test_bad_cmyk_profile_path_raises(self, analyzer, red_image):
        with pytest.raises(OSError, match="cannot open profile"):
            analyzer.analyze_image(red_image, cmyk_profile="/nonexistent/profile.icc")

    def test_incompatible_cmyk_profile_raises_value_error(
        self, analyzer, red_image, fully_transparent_image, tmp_path
    ):
        profile = tmp_path / "srgb.icc"
        profile.write_bytes(srgb_profile_bytes())
        for image in (red_image, fully_transparent_image):
            with pytest.raises(ValueError, match="cannot build sRGB to CMYK transform"):
                analyzer.analyze_image(image, cmyk_profile=profile)

    def test_imagecms_missing_raises_runtime(self, monkeypatch):
        monkeypatch.setattr("color_analysis_tool.color_spaces.converter._HAS_IMAGECMS", False)
        with pytest.raises(RuntimeError, match="LittleCMS"):
            ColorConverter.rgb_to_cmyk(1, 2, 3)

    def test_device_naive_works_without_imagecms(self, monkeypatch):
        # The naive formula must not depend on LittleCMS
        monkeypatch.setattr("color_analysis_tool.color_spaces.converter._HAS_IMAGECMS", False)
        assert ColorConverter.rgb_to_cmyk(255, 0, 0, method="device_naive") == (0, 100, 100, 0)

    def test_legacy_extractor_with_explicit_colors(self, analyzer, high_color_image):
        # Legacy pipeline with -c N: median-cut quantization branch
        result = analyzer.analyze_image(high_color_image, extractor="legacy", max_colors=16)
        assert result is not None
        assert 1 <= len(result.colors) <= 16
        assert abs(sum(c.weight for c in result.colors) - 100.0) < 0.5
