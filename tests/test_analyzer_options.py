"""Option and error-contract tests for ImageAnalyzer."""

import json

import pytest
from PIL import Image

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


class TestAlphaPolicyValidation:
    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [
            ({"alpha_policy": "magic"}, "alpha_policy"),
            ({"alpha_policy": []}, "alpha_policy"),
            ({"alpha_policy": 123}, "alpha_policy"),
            ({"alpha_policy": "composite"}, "background"),
            ({"alpha_policy": "visible", "background": "#ffffff"}, "background"),
            ({"alpha_policy": "composite", "background": "#12345g"}, "background"),
            ({"alpha_policy": "composite", "background": "red"}, "background"),
            ({"alpha_policy": "composite", "background": 123}, "background"),
        ],
    )
    def test_analyze_image_rejects_invalid_alpha_options(
        self, analyzer, red_image, kwargs, message
    ):
        with pytest.raises(ValueError, match=message):
            analyzer.analyze_image(red_image, **kwargs)

    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [
            ({"alpha_policy": "magic"}, "alpha_policy"),
            ({"alpha_policy": []}, "alpha_policy"),
            ({"alpha_policy": 123}, "alpha_policy"),
            ({"alpha_policy": "composite"}, "background"),
            ({"background": "fff"}, "background"),
            ({"alpha_policy": "composite", "background": "#12"}, "background"),
            ({"alpha_policy": "composite", "background": ["#fff"]}, "background"),
        ],
    )
    def test_batch_process_rejects_invalid_alpha_options_before_input_checks(
        self, analyzer, tmp_path, kwargs, message
    ):
        output_dir = tmp_path / "output"
        with pytest.raises(ValueError, match=message):
            analyzer.batch_process(tmp_path / "missing", output_dir, **kwargs)
        assert not output_dir.exists()

    @pytest.mark.parametrize(
        ("background", "expected"),
        [
            ("FFF", "#ffffff"),
            ("#AbC", "#aabbcc"),
            ("00FF00", "#00ff00"),
            ("#123456", "#123456"),
        ],
    )
    def test_analyze_image_normalizes_background(self, analyzer, red_image, background, expected):
        info = analyzer.analyze_image(red_image, alpha_policy="composite", background=background)
        assert info.run_configuration.alpha_policy == "composite"
        assert info.run_configuration.background == expected

    def test_batch_process_records_normalized_background(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (5, 5), (255, 0, 0)).save(input_dir / "red.png")
        output_dir = tmp_path / "output"
        result = analyzer.batch_process(
            input_dir,
            output_dir,
            output_format="json",
            alpha_policy="composite",
            background="#AbC",
        )
        manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
        assert manifest["options"]["alpha_policy"] == "composite"
        assert manifest["options"]["background"] == "#aabbcc"
        data = json.loads((output_dir / "red.png_analysis.json").read_text(encoding="utf-8"))
        assert data["run_configuration"]["alpha_policy"] == "composite"
        assert data["run_configuration"]["background"] == "#aabbcc"


class TestResourceBudgetValidation:
    @pytest.mark.parametrize(
        ("option", "value"),
        [
            ("max_pixels", True),
            ("max_pixels", 0),
            ("max_pixels", -5),
            ("max_pixels", 1.5),
            ("max_pixels", "10"),
            ("max_memory_mb", True),
            ("max_memory_mb", 0),
            ("max_memory_mb", -5),
            ("max_memory_mb", 1.5),
            ("max_memory_mb", "1"),
            ("time_budget_seconds", True),
            ("time_budget_seconds", 0),
            ("time_budget_seconds", -0.5),
            ("time_budget_seconds", float("nan")),
            ("time_budget_seconds", float("inf")),
            ("time_budget_seconds", "1"),
            ("allow_large_images", 0),
            ("allow_large_images", 1),
            ("allow_large_images", "true"),
            ("allow_large_images", None),
            ("allow_large_images", []),
        ],
    )
    def test_analyze_image_rejects_invalid_budget_options(self, analyzer, red_image, option, value):
        with pytest.raises(ValueError, match=option):
            analyzer.analyze_image(red_image, **{option: value})

    def test_huge_integer_time_budget_raises_value_error(self, analyzer, red_image):
        with pytest.raises(ValueError, match="time_budget_seconds"):
            analyzer.analyze_image(red_image, time_budget_seconds=10**400)

    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [
            ({"max_pixels": 0}, "max_pixels"),
            ({"max_memory_mb": "1"}, "max_memory_mb"),
            ({"time_budget_seconds": float("nan")}, "time_budget_seconds"),
            ({"time_budget_seconds": 10**400}, "time_budget_seconds"),
            ({"allow_large_images": 0}, "allow_large_images"),
            ({"allow_large_images": "true"}, "allow_large_images"),
            ({"allow_large_images": None}, "allow_large_images"),
        ],
    )
    def test_batch_process_rejects_invalid_budget_options_before_input_checks(
        self, analyzer, tmp_path, kwargs, message
    ):
        output_dir = tmp_path / "output"
        with pytest.raises(ValueError, match=message):
            analyzer.batch_process(tmp_path / "missing", output_dir, **kwargs)
        assert not output_dir.exists()

    def test_boundary_budget_values_are_accepted_and_recorded(self, analyzer, red_image):
        # The 10x10 red fixture has exactly 100 pixels: the cap is inclusive
        info = analyzer.analyze_image(
            red_image,
            max_pixels=100,
            max_memory_mb=1,
            time_budget_seconds=30,
            allow_large_images=True,
        )
        assert info is not None
        config = info.run_configuration
        assert config.max_pixels == 100
        assert config.max_memory_mb == 1
        assert config.time_budget_seconds == 30
        assert config.allow_large_images is True
