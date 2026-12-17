"""Tests for ImageAnalyzer using synthetic in-memory images."""

import json
import os
import stat
import subprocess
import sys
from dataclasses import replace
from importlib import resources

import jsonschema
import pandas as pd
import pytest
from PIL import Image, ImageCms

from color_analysis_tool import (
    ProfileRecord,
    RunConfiguration,
    TruncationRecord,
    __version__,
    color_spaces,
)
from color_analysis_tool.analyzer import (
    BatchResult,
    ColorConverter,
    ColorInfo,
    ImageAnalyzer,
    ImageInfo,
)
from color_analysis_tool.color_spaces.converter import cmyk_profile_record
from color_analysis_tool.provenance import clean_profile_name

from .helpers import (
    bundled_profile_bytes,
    bundled_profile_digest,
    bundled_profile_path,
    sha256_bytes,
    srgb_profile_bytes,
)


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


def _symlink_or_skip(link, target, *, target_is_directory=False):
    """Create a symlink or skip where the platform refuses it."""
    try:
        link.symlink_to(target, target_is_directory=target_is_directory)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlinks unavailable: {exc}")


# ── analyze_image ────────────────────────────────────────────────────────────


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


# ── save_analysis (txt) ───────────────────────────────────────────────────────


class TestSaveAnalysisTxt:
    def test_creates_txt_file(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info)
        assert (tmp_path / "red.png_analysis.txt").exists()

    def test_txt_contains_filename(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info)
        content = (tmp_path / "red.png_analysis.txt").read_text()
        assert "red.png" in content

    def test_txt_contains_dominant_color(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info)
        content = (tmp_path / "red.png_analysis.txt").read_text()
        assert "255" in content

    def test_stored_sort_order_recorded_by_default(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image, sort_by="hue")
        analyzer.save_analysis(tmp_path, info)
        content = (tmp_path / "red.png_analysis.txt").read_text()
        assert "sorted by hue" in content

    def test_invalid_format_raises(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        with pytest.raises(ValueError, match="output_format"):
            analyzer.save_analysis(tmp_path, info, output_format="xml")


# ── save_analysis (json) ─────────────────────────────────────────────────────


class TestSaveAnalysisJson:
    def test_creates_json_file(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="json")
        assert (tmp_path / "red.png_analysis.json").exists()

    def test_json_is_valid(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="json")
        data = json.loads((tmp_path / "red.png_analysis.json").read_text())
        assert data["filename"] == "red.png"
        assert "colors" in data
        assert "dominant_color" in data

    def test_json_matches_published_schema(
        self,
        analyzer,
        red_image,
        two_color_image,
        fully_transparent_image,
        tmp_path,
        monkeypatch,
    ):
        schema = json.loads(
            resources.files("color_analysis_tool")
            .joinpath("schemas/analysis-v2.json")
            .read_text(encoding="utf-8")
        )
        jsonschema.Draft202012Validator.check_schema(schema)
        validator = jsonschema.Draft202012Validator(schema)

        for image_path in (red_image, two_color_image, fully_transparent_image):
            info = analyzer.analyze_image(image_path)
            analyzer.save_analysis(tmp_path, info, output_format="json")
            data = json.loads((tmp_path / f"{image_path.name}_analysis.json").read_text())
            assert data["schema_version"] == "2.0"
            assert data["software_version"] == __version__
            validator.validate(data)

        monkeypatch.setattr("color_analysis_tool.io.exporters.MAX_OUTPUT_COLORS", 2)
        analyzer.save_analysis(tmp_path, _multi_color_info(3), output_format="json")
        data = json.loads((tmp_path / "multi.png_analysis.json").read_text())
        validator.validate(data)

    def test_json_dominant_color(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="json")
        data = json.loads((tmp_path / "red.png_analysis.json").read_text())
        assert data["dominant_color"] == [255, 0, 0]

    def test_json_color_fields(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="json")
        data = json.loads((tmp_path / "red.png_analysis.json").read_text())
        color = data["colors"][0]
        assert "rgb" in color
        assert "hex" in color
        assert "cmyk" in color
        assert "weight" in color
        assert "oklch" in color
        assert "wcag" in color
        assert "apca" in color
        assert "harmonies" in color

    def test_json_wcag_and_apca_structure(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="json")
        data = json.loads((tmp_path / "red.png_analysis.json").read_text())
        color = data["colors"][0]
        on_white = color["wcag"]["on_white"]
        assert set(on_white.keys()) == {"ratio", "aa", "aaa"}
        assert on_white["ratio"] == pytest.approx(4.0, abs=0.01)
        # The analyzed color is the dominant color: no self-comparison
        assert color["wcag"]["vs_dominant"] is None
        assert color["apca"]["status"] == "experimental"
        assert isinstance(color["apca"]["on_white"], float)

    def test_json_records_cmyk_profile(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="json")
        data = json.loads((tmp_path / "red.png_analysis.json").read_text())
        assert data["cmyk_profile"] == {
            "display_name": "FOGRA39 (ISO Coated v2)",
            "source": "assumed",
            "sha256": bundled_profile_digest(),
        }

    def test_json_records_stored_sort_order(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image, sort_by="brightness")
        analyzer.save_analysis(tmp_path, info, output_format="json")
        data = json.loads((tmp_path / "red.png_analysis.json").read_text())
        assert data["run_configuration"]["sort_order"] == "brightness"
        assert "sorted_by" not in data

    def test_json_explicit_sort_by_overrides_stored(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image, sort_by="hue")
        analyzer.save_analysis(tmp_path, info, sort_by="saturation", output_format="json")
        data = json.loads((tmp_path / "red.png_analysis.json").read_text())
        assert data["run_configuration"]["sort_order"] == "saturation"


# ── batch_process ─────────────────────────────────────────────────────────────


class TestBatchProcess:
    def test_processes_all_images(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        for name, color in [("a.png", (255, 0, 0)), ("b.png", (0, 255, 0))]:
            img = Image.new("RGB", (5, 5), color=color)
            img.save(input_dir / name)

        output_dir = tmp_path / "output"
        result = analyzer.batch_process(input_dir, output_dir)

        assert (output_dir / "a.png_analysis.txt").exists()
        assert (output_dir / "b.png_analysis.txt").exists()
        assert result == BatchResult(total=2, succeeded=2, failed=())

    def test_mirrors_subdirectory_structure(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        sub = input_dir / "sub"
        sub.mkdir(parents=True)
        img = Image.new("RGB", (5, 5), color=(0, 0, 255))
        img.save(sub / "c.png")

        output_dir = tmp_path / "output"
        analyzer.batch_process(input_dir, output_dir)

        assert (output_dir / "sub" / "c.png_analysis.txt").exists()

    def test_skips_directories_with_image_suffix(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        nested = input_dir / "archive.png"
        nested.mkdir(parents=True)
        Image.new("RGB", (5, 5), color=(0, 0, 255)).save(nested / "valid.jpg")

        output_dir = tmp_path / "output"
        result = analyzer.batch_process(input_dir, output_dir)

        assert result == BatchResult(total=1, succeeded=1, failed=())
        assert (output_dir / "archive.png" / "valid.jpg_analysis.txt").exists()

    def test_batch_json_output(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        img = Image.new("RGB", (5, 5), color=(10, 20, 30))
        img.save(input_dir / "img.png")

        output_dir = tmp_path / "output"
        analyzer.batch_process(input_dir, output_dir, output_format="json")

        assert (output_dir / "img.png_analysis.json").exists()

    def test_continues_after_save_failure(self, analyzer, tmp_path, monkeypatch):
        # A file whose report cannot be saved must not abort the batch
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        for name, color in [("a.png", (255, 0, 0)), ("b.png", (0, 255, 0))]:
            Image.new("RGB", (5, 5), color=color).save(input_dir / name)

        original_save = ImageAnalyzer.save_analysis

        def failing_save(self, output_dir, image_info, **kwargs):
            if image_info.filename == "a.png":
                raise OSError("simulated disk failure")
            return original_save(self, output_dir, image_info, **kwargs)

        monkeypatch.setattr(ImageAnalyzer, "save_analysis", failing_save)
        output_dir = tmp_path / "output"
        result = analyzer.batch_process(input_dir, output_dir)
        assert (output_dir / "b.png_analysis.txt").exists()
        assert result.total == 2
        assert result.succeeded == 1
        assert result.failed == (input_dir / "a.png",)

    def test_processes_files_in_sorted_order(self, analyzer, tmp_path, monkeypatch):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        for name in ("c.png", "a.png", "b.png"):
            Image.new("RGB", (5, 5), color=(1, 2, 3)).save(input_dir / name)

        processed = []
        original_analyze = ImageAnalyzer.analyze_image

        def recording_analyze(self, file_path, **kwargs):
            processed.append(file_path.name)
            return original_analyze(self, file_path, **kwargs)

        monkeypatch.setattr(ImageAnalyzer, "analyze_image", recording_analyze)
        analyzer.batch_process(input_dir, tmp_path / "output")
        assert processed == ["a.png", "b.png", "c.png"]

    def test_dataframe_output_rejected(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (5, 5), color=(255, 0, 0)).save(input_dir / "red.png")

        output_dir = tmp_path / "output"
        with pytest.raises(ValueError, match="dataframe"):
            analyzer.batch_process(input_dir, output_dir, output_format="dataframe")
        assert not output_dir.exists()

    def test_unknown_output_format_rejected(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        output_dir = tmp_path / "output"
        with pytest.raises(ValueError, match="output_format"):
            analyzer.batch_process(input_dir, output_dir, output_format="xml")
        assert not output_dir.exists()

    def test_missing_input_directory_raises(self, analyzer, tmp_path):
        with pytest.raises(FileNotFoundError, match="does not exist"):
            analyzer.batch_process(tmp_path / "missing", tmp_path / "output")

    def test_file_input_raises_not_a_directory(self, analyzer, red_image, tmp_path):
        with pytest.raises(NotADirectoryError, match="not a directory"):
            analyzer.batch_process(red_image, tmp_path / "output")

    def test_invalid_options_rejected_before_input_checks(self, analyzer, tmp_path):
        missing = tmp_path / "missing"
        output_dir = tmp_path / "output"
        with pytest.raises(ValueError, match="sort_by"):
            analyzer.batch_process(missing, output_dir, sort_by="bogus")
        with pytest.raises(ValueError, match="max_colors"):
            analyzer.batch_process(missing, output_dir, max_colors=300)
        with pytest.raises(ValueError, match="extractor"):
            analyzer.batch_process(missing, output_dir, extractor="magic")
        with pytest.raises(ValueError, match="harmony_engine"):
            analyzer.batch_process(missing, output_dir, harmony_engine="magic")
        with pytest.raises(ValueError, match="cmyk_method"):
            analyzer.batch_process(missing, output_dir, cmyk_method="magic")

    def test_empty_directory_returns_empty_result(self, analyzer, tmp_path):
        input_dir = tmp_path / "empty"
        input_dir.mkdir()
        result = analyzer.batch_process(input_dir, tmp_path / "output")
        assert result == BatchResult(total=0, succeeded=0, failed=())


class TestBatchSymlinks:
    def test_analyzes_symlinked_image_under_link_name(self, analyzer, tmp_path):
        originals = tmp_path / "originals"
        originals.mkdir()
        source = originals / "source.png"
        Image.new("RGB", (5, 5), color=(0, 200, 0)).save(source)

        input_dir = tmp_path / "input"
        input_dir.mkdir()
        link = input_dir / "linked.png"
        _symlink_or_skip(link, source)

        output_dir = tmp_path / "output"
        result = analyzer.batch_process(input_dir, output_dir)

        assert result == BatchResult(total=1, succeeded=1, failed=())
        report = output_dir / "linked.png_analysis.txt"
        assert report.exists()
        assert "Image Analysis for linked.png" in report.read_text()
        assert not (output_dir / "source.png_analysis.txt").exists()

    def test_traverses_symlinked_input_directory(self, analyzer, tmp_path):
        real_dir = tmp_path / "real"
        nested = real_dir / "nested"
        nested.mkdir(parents=True)
        Image.new("RGB", (5, 5), color=(0, 0, 255)).save(nested / "img.png")

        input_link = tmp_path / "input_link"
        _symlink_or_skip(input_link, real_dir, target_is_directory=True)

        output_dir = tmp_path / "output"
        result = analyzer.batch_process(input_link, output_dir)

        assert result == BatchResult(total=1, succeeded=1, failed=())
        assert (output_dir / "nested" / "img.png_analysis.txt").exists()


# ── save_analysis (css) ───────────────────────────────────────────────────────


class TestSaveAnalysisCss:
    def test_creates_three_files(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        assert (tmp_path / "red.png_tokens.css").exists()
        assert (tmp_path / "red.png_tokens.json").exists()
        assert (tmp_path / "red.png_tailwind.css").exists()

    def test_css_contains_custom_property(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        content = (tmp_path / "red.png_tokens.css").read_text()
        assert "--color-1:" in content
        assert "#ff0000" in content

    def test_css_contains_root_selector(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        content = (tmp_path / "red.png_tokens.css").read_text()
        assert ":root {" in content

    def test_css_dominant_property(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        content = (tmp_path / "red.png_tokens.css").read_text()
        assert "--color-dominant:" in content

    def test_css_records_sort_order(self, analyzer, two_color_image, tmp_path):
        # Regression: the CSS header must record the actual sort criterion
        info = analyzer.analyze_image(two_color_image, sort_by="hue")
        analyzer.save_analysis(tmp_path, info, output_format="css")
        content = (tmp_path / "two_color.png_tokens.css").read_text()
        assert "sorted by hue" in content

    def test_css_explicit_sort_by_overrides_stored(self, analyzer, two_color_image, tmp_path):
        info = analyzer.analyze_image(two_color_image, sort_by="hue")
        analyzer.save_analysis(tmp_path, info, sort_by="brightness", output_format="css")
        content = (tmp_path / "two_color.png_tokens.css").read_text()
        assert "sorted by brightness" in content

    def test_tokens_json_is_valid(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        data = json.loads((tmp_path / "red.png_tokens.json").read_text())
        assert "$schema" in data
        assert "palette" in data
        assert "color-1" in data["palette"]

    def test_tokens_json_color_type(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        data = json.loads((tmp_path / "red.png_tokens.json").read_text())
        entry = data["palette"]["color-1"]
        assert entry["$type"] == "color"
        assert entry["$value"] == "#ff0000"

    def test_tokens_json_dominant_entry(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        data = json.loads((tmp_path / "red.png_tokens.json").read_text())
        assert "color-dominant" in data["palette"]

    def test_tailwind_contains_theme_block(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        content = (tmp_path / "red.png_tailwind.css").read_text()
        assert "@theme {" in content
        assert "oklch(" in content

    def test_tailwind_import_hint_names_generated_file(self, analyzer, red_image, tmp_path):
        # The import hint must reference the file actually written
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        content = (tmp_path / "red.png_tailwind.css").read_text()
        assert '@import "./red.png_tailwind.css"' in content

    def test_tailwind_uses_css_variable_keys(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        content = (tmp_path / "red.png_tailwind.css").read_text()
        assert "--color-red-png-1:" in content
        assert "--color-red-png-dominant:" in content

    def test_generated_css_and_token_files_are_ascii(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        for name in (
            "red.png_tokens.css",
            "red.png_tokens.json",
            "red.png_tailwind.css",
        ):
            assert (tmp_path / name).read_text(encoding="utf-8").isascii()

    def test_css_and_token_weight_separator_is_ascii(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        css = (tmp_path / "red.png_tokens.css").read_text()
        tokens = json.loads((tmp_path / "red.png_tokens.json").read_text())
        assert "/* RGB(255, 0, 0) | 100.0% */" in css
        assert tokens["palette"]["color-1"]["$description"] == ("RGB(255, 0, 0) | 100.0% of image")

    def test_batch_css_output(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        img = Image.new("RGB", (5, 5), color=(0, 128, 255))
        img.save(input_dir / "img.png")

        output_dir = tmp_path / "output"
        analyzer.batch_process(input_dir, output_dir, output_format="css")

        assert (output_dir / "img.png_tokens.css").exists()
        assert (output_dir / "img.png_tokens.json").exists()
        assert (output_dir / "img.png_tailwind.css").exists()

    def test_tailwind_key_sanitized(self, analyzer, tmp_path):
        img = Image.new("RGB", (5, 5), color=(255, 0, 0))
        path = tmp_path / "my image 01.png"
        img.save(path)
        info = analyzer.analyze_image(path)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        content = (tmp_path / "my image 01.png_tailwind.css").read_text()
        assert "--color-my-image-01-png-1:" in content


# ── save_analysis (dataframe) ─────────────────────────────────────────────────


class TestSaveAnalysisDataframe:
    EXPECTED_COLUMNS = [
        "hex",
        "rgb_r",
        "rgb_g",
        "rgb_b",
        "cmyk_c",
        "cmyk_m",
        "cmyk_y",
        "cmyk_k",
        "weight",
        "oklab_l",
        "oklab_a",
        "oklab_b",
        "oklch_l",
        "oklch_c",
        "oklch_h",
        "lab_l",
        "lab_a",
        "lab_b",
        "xyz_x",
        "xyz_y",
        "xyz_z",
        "wcag_on_white_ratio",
        "wcag_on_white_aa",
        "wcag_on_white_aaa",
        "wcag_on_black_ratio",
        "wcag_on_black_aa",
        "wcag_on_black_aaa",
        "wcag_vs_dominant_ratio",
        "wcag_vs_dominant_aa",
        "wcag_vs_dominant_aaa",
        "apca_on_white",
        "apca_on_black",
    ]

    def test_returns_dataframe_with_expected_shape(self, analyzer, two_color_image, tmp_path):
        info = analyzer.analyze_image(two_color_image)
        result = analyzer.save_analysis(tmp_path, info, output_format="dataframe")
        assert isinstance(result, pd.DataFrame)
        assert result.shape == (2, 32)

    def test_columns_match_documented_schema(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        result = analyzer.save_analysis(tmp_path, info, output_format="dataframe")
        assert list(result.columns) == self.EXPECTED_COLUMNS

    def test_rows_match_color_values(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        row = analyzer.save_analysis(tmp_path, info, output_format="dataframe").iloc[0]
        color = info.colors[0]
        assert row["hex"] == "#ff0000"
        assert (row["rgb_r"], row["rgb_g"], row["rgb_b"]) == (255, 0, 0)
        assert (row["cmyk_c"], row["cmyk_m"], row["cmyk_y"], row["cmyk_k"]) == color.cmyk
        assert row["weight"] == 100.0
        assert (row["oklab_l"], row["oklab_a"], row["oklab_b"]) == pytest.approx(
            ColorConverter.rgb_to_oklab((255, 0, 0))
        )
        assert (row["oklch_l"], row["oklch_c"], row["oklch_h"]) == pytest.approx(color.oklch)
        assert (row["lab_l"], row["lab_a"], row["lab_b"]) == pytest.approx(
            ColorConverter.rgb_to_lab((255, 0, 0))
        )
        assert (row["xyz_x"], row["xyz_y"], row["xyz_z"]) == pytest.approx(
            ColorConverter.rgb_to_xyz((255, 0, 0))
        )
        assert row["wcag_on_white_ratio"] == pytest.approx(4.0, abs=0.01)
        assert not row["wcag_on_white_aa"]
        assert not row["wcag_on_white_aaa"]
        assert row["apca_on_white"] == pytest.approx(color.contrast.on_white.apca_lc)
        assert pd.isna(row["wcag_vs_dominant_ratio"])

    def test_vs_dominant_contrast_for_non_dominant_color(self, analyzer, two_color_image, tmp_path):
        info = analyzer.analyze_image(two_color_image)
        result = analyzer.save_analysis(tmp_path, info, output_format="dataframe")
        dominant_hex = ColorConverter.rgb_to_hex(info.dominant_color)
        dominant = result[result["hex"] == dominant_hex].iloc[0]
        other = result[result["hex"] != dominant_hex].iloc[0]
        assert pd.isna(dominant["wcag_vs_dominant_ratio"])
        assert other["wcag_vs_dominant_ratio"] == pytest.approx(2.15, abs=0.01)
        assert not other["wcag_vs_dominant_aa"]

    def test_writes_no_files(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        output_dir = tmp_path / "output"
        result = analyzer.save_analysis(output_dir, info, output_format="dataframe")
        assert result is not None
        assert not output_dir.exists()

    def test_empty_palette_keeps_columns(self, analyzer, fully_transparent_image, tmp_path):
        info = analyzer.analyze_image(fully_transparent_image)
        result = analyzer.save_analysis(tmp_path, info, output_format="dataframe")
        assert result.shape == (0, len(self.EXPECTED_COLUMNS))
        assert result.attrs["dominant_color"] is None

    def test_attrs_carry_schema_and_provenance(self, analyzer, two_color_image, tmp_path):
        info = analyzer.analyze_image(two_color_image)
        result = analyzer.save_analysis(tmp_path, info, output_format="dataframe")
        attrs = result.attrs
        assert attrs["schema_version"] == "2.0"
        assert attrs["software_version"] == __version__
        assert attrs["filename"] == "two_color.png"
        assert attrs["dimensions"] == {"width": 10, "height": 10}
        assert attrs["format"] == "PNG"
        assert attrs["dominant_color"] == list(info.dominant_color)
        assert attrs["input_profile"] == {
            "display_name": "sRGB",
            "source": "assumed",
            "sha256": None,
        }
        assert attrs["cmyk_profile"] == {
            "display_name": "FOGRA39 (ISO Coated v2)",
            "source": "assumed",
            "sha256": bundled_profile_digest(),
        }
        config = attrs["run_configuration"]
        assert config["extractor"] == "perceptual"
        assert config["harmony_engine"] == "oklch"
        assert config["cmyk_method"] == "icc"
        assert config["distance_metric"] == "ciede2000"
        assert config["max_colors"] == "auto"
        assert config["k"] is None
        assert config["seed"] == 0
        assert config["merge_delta_e"] == 2.2
        assert config["sample_cap"] == 4096
        assert config["auto_palette_threshold"] == 256
        assert config["auto_palette_size"] == 32
        assert config["sort_order"] == "frequency"
        assert config["truncation"] is None

    def test_attrs_record_sort_override(self, analyzer, two_color_image, tmp_path):
        info = analyzer.analyze_image(two_color_image)
        result = analyzer.save_analysis(tmp_path, info, sort_by="hue", output_format="dataframe")
        assert result.attrs["run_configuration"]["sort_order"] == "hue"

    def test_rows_without_contrast_have_null_contrast_columns(self, analyzer, tmp_path):
        result = analyzer.save_analysis(tmp_path, _multi_color_info(3), output_format="dataframe")
        assert result.shape == (3, len(self.EXPECTED_COLUMNS))
        contrast_columns = [
            column for column in self.EXPECTED_COLUMNS if column.startswith(("wcag_", "apca_"))
        ]
        assert result[contrast_columns].isna().all().all()

    def test_returns_all_rows_beyond_file_export_cap(self, analyzer, tmp_path):
        result = analyzer.save_analysis(
            tmp_path, _multi_color_info(1001), output_format="dataframe"
        )
        assert result.shape == (1001, len(self.EXPECTED_COLUMNS))

    def test_missing_pandas_raises_import_error(self, analyzer, red_image, tmp_path, monkeypatch):
        info = analyzer.analyze_image(red_image)
        monkeypatch.setitem(sys.modules, "pandas", None)
        with pytest.raises(ImportError, match="pandas"):
            analyzer.save_analysis(tmp_path, info, output_format="dataframe")


# ── alpha channel handling ─────────────────────────────────────────────────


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


def _make_two_color_image(path, top, bottom, size=10):
    """Build an image: top half `top` color, bottom half `bottom` color."""
    img = Image.new("RGB", (size, size), color=top)
    for y in range(size // 2, size):
        for x in range(size):
            img.putpixel((x, y), bottom)
    img.save(path)
    return path


# ── sort orders ─────────────────────────────────────────────────────────────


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


# ── image modes and input robustness ────────────────────────────────────────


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


# ── color-managed ingestion ──────────────────────────────────────────────────


class TestInputProfiles:
    def test_untagged_rgb_assumes_srgb(self, analyzer, red_image):
        result = analyzer.analyze_image(red_image)
        assert result.input_profile == ProfileRecord("sRGB", "assumed", None)
        assert result.dominant_color == (255, 0, 0)

    def test_embedded_srgb_profile_preserves_alpha(self, analyzer, tmp_path):
        img = Image.new("RGBA", (4, 4), (255, 0, 0, 128))
        img.putpixel((0, 0), (0, 255, 0, 0))
        path = tmp_path / "embedded-rgba.png"
        profile_bytes = srgb_profile_bytes()
        img.save(path, icc_profile=profile_bytes)
        result = analyzer.analyze_image(path)
        assert result.input_profile == ProfileRecord(
            "sRGB built-in", "embedded", sha256_bytes(profile_bytes)
        )
        assert result.dominant_color == (255, 0, 0)
        assert result.colors[0].weight == 100.0

    def test_explicit_profile_overrides_embedded_profile(self, analyzer, tmp_path):
        path = tmp_path / "mis-tagged.png"
        Image.new("RGB", (4, 4), (255, 0, 0)).save(path, icc_profile=b"invalid profile")
        profile = tmp_path / "working-srgb.icc"
        profile_bytes = srgb_profile_bytes()
        profile.write_bytes(profile_bytes)
        result = analyzer.analyze_image(path, input_profile=profile)
        assert result.input_profile == ProfileRecord(
            "working-srgb.icc", "explicit", sha256_bytes(profile_bytes)
        )
        assert result.dominant_color == (255, 0, 0)

    def test_invalid_embedded_profile_returns_none(self, analyzer, tmp_path):
        path = tmp_path / "invalid-profile.png"
        Image.new("RGB", (4, 4), (255, 0, 0)).save(path, icc_profile=b"invalid profile")
        assert analyzer.analyze_image(path) is None

    def test_embedded_pycms_error_returns_none(self, analyzer, tmp_path, monkeypatch):
        path = tmp_path / "embedded-profile.png"
        Image.new("RGB", (4, 4), (255, 0, 0)).save(path, icc_profile=srgb_profile_bytes())

        def raise_profile_error(_):
            raise ImageCms.PyCMSError("invalid profile")

        monkeypatch.setattr(
            "color_analysis_tool.color_spaces.ingestion.ImageCms.ImageCmsProfile",
            raise_profile_error,
        )
        assert analyzer.analyze_image(path) is None

    def test_missing_explicit_profile_raises(self, analyzer, red_image, tmp_path):
        with pytest.raises(OSError, match="cannot open profile"):
            analyzer.analyze_image(red_image, input_profile=tmp_path / "missing.icc")

    def test_untagged_cmyk_uses_fogra39(self, analyzer, tmp_path):
        path = tmp_path / "untagged-cmyk.tiff"
        Image.new("CMYK", (4, 4), (0, 255, 255, 0)).save(path)
        result = analyzer.analyze_image(path)
        assert result.input_profile == ProfileRecord(
            "FOGRA39 (ISO Coated v2)", "assumed", bundled_profile_digest()
        )
        assert result.dominant_color == (221, 43, 28)
        assert result.dominant_color != (255, 0, 0)

    def test_embedded_cmyk_profile_is_used(self, analyzer, tmp_path):
        path = tmp_path / "embedded-cmyk.tiff"
        with open(bundled_profile_path(), "rb") as profile_file:
            profile_data = profile_file.read()
        Image.new("CMYK", (4, 4), (0, 255, 255, 0)).save(path, icc_profile=profile_data)
        result = analyzer.analyze_image(path)
        assert result.input_profile == ProfileRecord(
            "ISO Coated v2 (ECI)", "embedded", sha256_bytes(profile_data)
        )
        assert result.dominant_color == (221, 43, 28)

    def test_palette_image_with_embedded_profile(self, analyzer, tmp_path):
        img = Image.new("P", (4, 4), color=0)
        img.putpalette([255, 0, 0] + [0, 0, 0] * 255)
        path = tmp_path / "palette-profile.png"
        profile_bytes = srgb_profile_bytes()
        img.save(path, icc_profile=profile_bytes)
        result = analyzer.analyze_image(path)
        assert result.input_profile == ProfileRecord(
            "sRGB built-in", "embedded", sha256_bytes(profile_bytes)
        )
        assert result.dominant_color == (255, 0, 0)

    def test_managed_ingestion_requires_littlecms(self, analyzer, red_image, tmp_path, monkeypatch):
        monkeypatch.setattr("color_analysis_tool.color_spaces.ingestion._HAS_IMAGECMS", False)
        assert analyzer.analyze_image(red_image).input_profile == ProfileRecord(
            "sRGB", "assumed", None
        )
        path = tmp_path / "untagged-cmyk.tiff"
        Image.new("CMYK", (4, 4), (0, 255, 255, 0)).save(path)
        with pytest.raises(RuntimeError, match="LittleCMS"):
            analyzer.analyze_image(path)

    def test_incompatible_explicit_profile_returns_none(self, analyzer, red_image):
        result = analyzer.analyze_image(red_image, input_profile=bundled_profile_path())
        assert result is None

    def test_batch_continues_after_transform_failure(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        with open(bundled_profile_path(), "rb") as profile_file:
            profile_data = profile_file.read()
        Image.new("RGB", (4, 4), (255, 0, 0)).save(
            input_dir / "bad.tiff",
            icc_profile=profile_data,
        )
        Image.new("RGB", (4, 4), (0, 255, 0)).save(input_dir / "good.png")
        output_dir = tmp_path / "output"
        result = analyzer.batch_process(input_dir, output_dir)
        assert not (output_dir / "bad.tiff_analysis.txt").exists()
        assert (output_dir / "good.png_analysis.txt").exists()
        assert result.total == 2
        assert result.succeeded == 1
        assert result.failed == (input_dir / "bad.tiff",)

    def test_invalid_explicit_profile_contents_raise(self, analyzer, red_image, tmp_path):
        profile = tmp_path / "invalid.icc"
        profile.write_bytes(b"invalid profile")
        with pytest.raises(OSError, match="cannot open profile"):
            analyzer.analyze_image(red_image, input_profile=profile)

    def test_whitespace_profile_name_uses_nonempty_fallback(self, analyzer, tmp_path, monkeypatch):
        path = tmp_path / "embedded-profile.png"
        profile_bytes = srgb_profile_bytes()
        Image.new("RGB", (4, 4), (255, 0, 0)).save(path, icc_profile=profile_bytes)
        monkeypatch.setattr(
            "color_analysis_tool.color_spaces.ingestion.ImageCms.getProfileName",
            lambda _: "   ",
        )
        result = analyzer.analyze_image(path)
        assert result.input_profile == ProfileRecord(
            "Unnamed ICC profile", "embedded", sha256_bytes(profile_bytes)
        )
        analyzer.save_analysis(tmp_path, result, output_format="json")
        data = json.loads((tmp_path / "embedded-profile.png_analysis.json").read_text())
        schema = json.loads(
            resources.files("color_analysis_tool")
            .joinpath("schemas/analysis-v2.json")
            .read_text(encoding="utf-8")
        )
        jsonschema.validate(data, schema)

    def test_profile_name_control_characters_become_spaces(self):
        assert clean_profile_name("Foo\nBar") == "Foo Bar"
        assert clean_profile_name("A\tB\r\nC") == "A B C"
        assert clean_profile_name(" \n\t ") == "Unnamed ICC profile"

    def test_input_profile_is_recorded_in_every_output(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info)
        analyzer.save_analysis(tmp_path, info, output_format="json")
        analyzer.save_analysis(tmp_path, info, output_format="css")

        text = (tmp_path / "red.png_analysis.txt").read_text()
        data = json.loads((tmp_path / "red.png_analysis.json").read_text())
        css = (tmp_path / "red.png_tokens.css").read_text()
        tokens = json.loads((tmp_path / "red.png_tokens.json").read_text())
        tailwind = (tmp_path / "red.png_tailwind.css").read_text()
        assert "Input Profile: sRGB [assumed]" in text
        assert data["input_profile"] == {
            "display_name": "sRGB",
            "source": "assumed",
            "sha256": None,
        }
        assert "Input profile: sRGB [assumed]" in css
        assert tokens["$metadata"]["input_profile"] == data["input_profile"]
        assert "Input profile: sRGB [assumed]" in tailwind

    def test_batch_forwards_input_profile(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (4, 4), (255, 0, 0)).save(input_dir / "red.png")
        profile = tmp_path / "working-srgb.icc"
        profile_bytes = srgb_profile_bytes()
        profile.write_bytes(profile_bytes)
        analyzer.batch_process(
            input_dir,
            tmp_path / "output",
            output_format="json",
            input_profile=profile,
        )
        data = json.loads((tmp_path / "output/red.png_analysis.json").read_text())
        assert data["input_profile"] == {
            "display_name": "working-srgb.icc",
            "source": "explicit",
            "sha256": sha256_bytes(profile_bytes),
        }


# ── save_analysis edge cases ─────────────────────────────────────────────────


class TestSaveAnalysisEdgeCases:
    def test_input_base_mismatch_writes_flat(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        out = tmp_path / "out"
        analyzer.save_analysis(out, info, input_base=tmp_path / "elsewhere", file_path=red_image)
        assert (out / "red.png_analysis.txt").exists()

    def test_css_output_with_empty_palette(self, analyzer, fully_transparent_image, tmp_path):
        info = analyzer.analyze_image(fully_transparent_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        css = (tmp_path / "transparent.png_tokens.css").read_text()
        assert ":root {" in css
        assert "--color-dominant" not in css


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


class TestAtomicWrites:
    def test_staging_uses_bounded_temp_prefix(self, analyzer, red_image, tmp_path, monkeypatch):
        from color_analysis_tool.io import exporters

        info = analyzer.analyze_image(red_image)
        real_create = exporters._create_staging_file
        names = []
        modes = []

        def recording_create(directory, mode):
            modes.append(mode)
            fd, tmp_name = real_create(directory, mode)
            names.append(os.path.basename(tmp_name))
            return fd, tmp_name

        monkeypatch.setattr(exporters, "_create_staging_file", recording_create)
        analyzer.save_analysis(tmp_path, info, output_format="css")

        assert len(names) == 3
        assert modes == [0o666, 0o666, 0o666]
        assert all(name.startswith(".") and len(name) <= 64 for name in names)

    def test_staging_retries_on_existing_temp_file(self, tmp_path, monkeypatch):
        from color_analysis_tool.io import exporters

        target = tmp_path / "report.txt"
        collision = tmp_path / ".color-analysis-aaaaaaaaaaaaaaaa.tmp"
        collision.write_text("existing", encoding="utf-8")
        candidates = iter(["a" * 16, "b" * 16])
        monkeypatch.setattr(exporters.secrets, "token_hex", lambda _n: next(candidates))
        exporters._write_texts_atomic([(target, "content\n")])

        assert target.read_text(encoding="utf-8") == "content\n"
        assert collision.read_text(encoding="utf-8") == "existing"

    def test_atomic_write_preserves_line_endings(self, tmp_path):
        from color_analysis_tool.io import exporters

        target = tmp_path / "report.css"
        exporters._write_texts_atomic([(target, "a\nb\r\nc\n")])
        assert target.read_bytes() == b"a\nb\r\nc\n"

    def test_atomic_write_does_not_change_process_umask(self, tmp_path, monkeypatch):
        from color_analysis_tool.io import exporters

        def fail_umask(_mask):
            raise AssertionError("os.umask must not be called")

        monkeypatch.setattr(exporters.os, "umask", fail_umask)
        target = tmp_path / "report.txt"
        exporters._write_texts_atomic([(target, "content\n")])
        assert target.read_text(encoding="utf-8") == "content\n"

    @pytest.mark.skipif(os.name == "nt", reason="POSIX filename limits are 255 bytes")
    def test_long_destination_name_fits_bounded_temp_prefix(self, tmp_path):
        from color_analysis_tool.io import exporters

        target = tmp_path / ("a" * 251 + ".txt")
        exporters._write_texts_atomic([(target, "content")])
        assert target.read_text(encoding="utf-8") == "content"

    @pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits differ on Windows")
    def test_replace_preserves_existing_report_permissions(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info)
        report = tmp_path / "red.png_analysis.txt"
        report.chmod(0o640)
        analyzer.save_analysis(tmp_path, info)
        assert stat.S_IMODE(report.stat().st_mode) == 0o640

    @pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits differ on Windows")
    def test_existing_report_stages_with_destination_mode(
        self, analyzer, red_image, tmp_path, monkeypatch
    ):
        from color_analysis_tool.io import exporters

        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info)
        report = tmp_path / "red.png_analysis.txt"
        report.chmod(0o640)
        real_create = exporters._create_staging_file
        requested_modes = []
        staging_modes = []

        def recording_create(directory, mode):
            fd, tmp_name = real_create(directory, mode)
            requested_modes.append(mode)
            staging_modes.append(stat.S_IMODE(os.fstat(fd).st_mode))
            return fd, tmp_name

        monkeypatch.setattr(exporters, "_create_staging_file", recording_create)
        analyzer.save_analysis(tmp_path, info)

        assert requested_modes == [0o640]
        assert all((stage & ~0o640) == 0 for stage in staging_modes)
        assert stat.S_IMODE(report.stat().st_mode) == 0o640

    @pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits differ on Windows")
    def test_new_report_respects_process_umask(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        previous_umask = os.umask(0o027)
        try:
            analyzer.save_analysis(tmp_path, info)
        finally:
            os.umask(previous_umask)
        report = tmp_path / "red.png_analysis.txt"
        assert stat.S_IMODE(report.stat().st_mode) == 0o640

    def test_failed_replace_preserves_existing_report(
        self, analyzer, red_image, tmp_path, monkeypatch
    ):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info)
        report = tmp_path / "red.png_analysis.txt"
        report.write_text("previous contents")

        def failing_replace(src, dst):
            raise OSError("simulated replace failure")

        monkeypatch.setattr("color_analysis_tool.io.exporters.os.replace", failing_replace)
        with pytest.raises(OSError, match="simulated replace failure"):
            analyzer.save_analysis(tmp_path, info)

        assert report.read_text() == "previous contents"
        assert not any(p.suffix == ".tmp" for p in tmp_path.iterdir())

    def test_failed_replace_leaves_no_partial_css_bundle(
        self, analyzer, red_image, tmp_path, monkeypatch
    ):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        names = (
            "red.png_tokens.css",
            "red.png_tokens.json",
            "red.png_tailwind.css",
        )
        expected = {name: (tmp_path / name).read_bytes() for name in names}

        def failing_replace(src, dst):
            raise OSError("simulated replace failure")

        monkeypatch.setattr("color_analysis_tool.io.exporters.os.replace", failing_replace)
        with pytest.raises(OSError, match="simulated replace failure"):
            analyzer.save_analysis(tmp_path, info, output_format="css")

        for name in names:
            assert (tmp_path / name).read_bytes() == expected[name]
        assert not any(p.suffix == ".tmp" for p in tmp_path.iterdir())

    def test_css_staging_failure_preserves_existing_files(
        self, analyzer, red_image, tmp_path, monkeypatch
    ):
        from color_analysis_tool.io import exporters

        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        names = (
            "red.png_tokens.css",
            "red.png_tokens.json",
            "red.png_tailwind.css",
        )
        expected = {name: (tmp_path / name).read_bytes() for name in names}
        real_create = exporters._create_staging_file
        calls = []

        def failing_create(directory, mode):
            calls.append(1)
            if len(calls) == 2:
                raise OSError("simulated staging failure")
            return real_create(directory, mode)

        monkeypatch.setattr(exporters, "_create_staging_file", failing_create)
        with pytest.raises(OSError, match="simulated staging failure"):
            analyzer.save_analysis(tmp_path, info, output_format="css")

        for name in names:
            assert (tmp_path / name).read_bytes() == expected[name]
        assert not any(p.suffix == ".tmp" for p in tmp_path.iterdir())

    def test_css_all_files_staged_before_any_replacement(
        self, analyzer, red_image, tmp_path, monkeypatch
    ):
        from color_analysis_tool.io import exporters

        info = analyzer.analyze_image(red_image)
        names = (
            "red.png_tokens.css",
            "red.png_tokens.json",
            "red.png_tailwind.css",
        )
        for name in names:
            (tmp_path / name).write_text(f"previous {name}")
        real_replace = exporters.os.replace
        observed = {}

        def recording_replace(src, dst):
            if not observed:
                observed["temp_files"] = [p for p in tmp_path.iterdir() if p.suffix == ".tmp"]
                observed["targets"] = {name: (tmp_path / name).read_text() for name in names}
            real_replace(src, dst)

        monkeypatch.setattr(exporters.os, "replace", recording_replace)
        analyzer.save_analysis(tmp_path, info, output_format="css")

        # All three temp files exist and no target changed before the first rename
        assert len(observed["temp_files"]) == 3
        assert observed["targets"] == {name: f"previous {name}" for name in names}
        assert not any(p.suffix == ".tmp" for p in tmp_path.iterdir())
        assert (tmp_path / "red.png_tokens.css").read_text().startswith("/* Color palette")

    def test_mid_bundle_replace_failure_cleans_staged_files(
        self, analyzer, red_image, tmp_path, monkeypatch
    ):
        from color_analysis_tool.io import exporters

        info = analyzer.analyze_image(red_image)
        real_replace = exporters.os.replace
        failing_target = tmp_path / "red.png_tokens.json"
        successful_replaces = []

        def failing_replace(src, dst):
            if dst == failing_target:
                raise OSError("simulated replace failure")
            successful_replaces.append(dst)
            real_replace(src, dst)

        monkeypatch.setattr(exporters.os, "replace", failing_replace)
        with pytest.raises(OSError, match="simulated replace failure"):
            analyzer.save_analysis(tmp_path, info, output_format="css")

        # The failure happened after the first rename, so cleanup must tolerate
        # temp paths that have already been moved to their targets
        assert successful_replaces
        assert not any(p.suffix == ".tmp" for p in tmp_path.iterdir())


# ── filename sanitization in generated files ─────────────────────────────────


class TestFilenameSanitization:
    @staticmethod
    def _info(filename, rgb=(255, 0, 0)):
        # Synthetic result: hostile names never touch the disk, keeping these
        # tests portable to platforms that forbid such filenames (Windows)
        color = ColorInfo(
            rgb=rgb,
            hex=ColorConverter.rgb_to_hex(rgb),
            cmyk=ColorConverter.rgb_to_cmyk(*rgb),
            weight=100.0,
            oklch=ColorConverter.rgb_to_oklch(rgb),
            harmonies={},
        )
        return ImageInfo(
            filename=filename,
            dimensions=(5, 5),
            format="PNG",
            colors=[color],
            dominant_color=rgb,
        )

    def test_newline_stripped_from_css_artifacts(self, analyzer, tmp_path):
        # A newline in the filename must not inject lines into generated
        # stylesheets or theme files
        info = self._info("x.png\ninjected: yes")
        analyzer.save_analysis(tmp_path, info, output_format="css")
        css_files = list(tmp_path.glob("x.png injected*_tokens.css"))
        theme_files = list(tmp_path.glob("x.png injected*_tailwind.css"))
        assert len(css_files) == 1 and len(theme_files) == 1
        for content in (css_files[0].read_text(), theme_files[0].read_text()):
            assert not any(line.strip() == "injected: yes" for line in content.split("\n"))

    def test_newline_stripped_from_txt_report(self, analyzer, tmp_path):
        # A newline in the filename must not forge extra report lines
        info = self._info("x\nDominant Color: RGB(9, 9, 9).png", rgb=(1, 2, 3))
        analyzer.save_analysis(tmp_path, info)
        reports = list(tmp_path.glob("x Dominant Color*_analysis.txt"))
        assert len(reports) == 1
        lines = reports[0].read_text().split("\n")
        assert not any(line.startswith("Dominant Color: RGB(9") for line in lines)
        assert any(line == "Dominant Color: RGB(1, 2, 3)" for line in lines)

    def test_newline_stripped_from_txt_cmyk_profile(self, analyzer, tmp_path):
        # A newline in cmyk_profile must not forge extra report lines
        info = replace(
            self._info("plain.png"),
            cmyk_profile=ProfileRecord("evil\nDominant Color: RGB(9, 9, 9)", "explicit", None),
        )
        analyzer.save_analysis(tmp_path, info)
        lines = (tmp_path / "plain.png_analysis.txt").read_text().split("\n")
        assert not any(line.startswith("Dominant Color: RGB(9") for line in lines)
        assert any("CMYK (evil Dominant Color: RGB(9, 9, 9) [explicit]):" in line for line in lines)

    def test_comment_terminator_and_control_chars_stripped(self):
        # Filenames cannot contain '/', so */ is defense in depth; control
        # characters are reachable on POSIX filesystems
        from color_analysis_tool.io.exporters import _sanitize_display_name

        assert _sanitize_display_name("evil*/inject.png") == "evilinject.png"
        assert _sanitize_display_name("x**// body") == "x body"
        assert _sanitize_display_name("a*\x00/ b") == "a b"
        assert _sanitize_display_name("**//") == ""
        assert _sanitize_display_name("a\x07b\x1b.png") == "ab.png"
        assert _sanitize_display_name("plain.png") == "plain.png"

    def test_output_stem_unchanged_for_clean_names(self):
        # Normal filenames keep their familiar output names, no digest
        from color_analysis_tool.io.exporters import _safe_output_stem

        assert _safe_output_stem("photo.png") == "photo.png"

    def test_output_stem_collision_resistant(self, analyzer, tmp_path):
        # Regression: two files whose names sanitize identically must not
        # overwrite each other's reports
        for name in ("a\nb.png", "a b.png"):
            analyzer.save_analysis(tmp_path, self._info(name))
        reports = list(tmp_path.glob("a b.png*_analysis.txt"))
        assert len(reports) == 2
        assert reports[0].name != reports[1].name

    def test_output_stem_replaces_backslash(self, analyzer, tmp_path):
        # Backslash is legal in POSIX filenames but a separator on Windows
        analyzer.save_analysis(tmp_path, self._info("dir\\evil.png"))
        (produced,) = [p for p in tmp_path.glob("*_analysis.txt")]
        assert "\\" not in produced.name
        assert produced.name.startswith("dir-evil.png-")

    def test_output_stem_cannot_traverse(self, analyzer, tmp_path):
        # Synthetic ImageInfo filenames never touched a disk, so they can
        # carry separators; output paths must stay inside output_dir
        analyzer.save_analysis(tmp_path, self._info("../../outside.png"))
        analyzer.save_analysis(tmp_path, self._info("/abs/path.png"))
        produced = list(tmp_path.glob("*_analysis.txt"))
        assert len(produced) == 2
        for path in produced:
            assert path.parent == tmp_path
            assert "/" not in path.name and "\\" not in path.name

    def test_output_stem_replaces_windows_invalid_chars(self, analyzer, tmp_path):
        # A colon makes a name drive-relative on Windows and addresses NTFS
        # alternate data streams; it must not survive into the output name
        analyzer.save_analysis(tmp_path, self._info("C:escape.png"))
        analyzer.save_analysis(tmp_path, self._info("name:stream.png"))
        produced = list(tmp_path.glob("*_analysis.txt"))
        assert len(produced) == 2
        for path in produced:
            assert path.parent == tmp_path
            assert ":" not in path.name

    def test_non_utf8_filename_digest_does_not_raise(self):
        # Regression: POSIX filenames may carry non-UTF-8 bytes, surfaced as
        # surrogate escapes; os.fsencode round-trips them where strict UTF-8
        # encoding would raise UnicodeEncodeError and abort the batch
        from color_analysis_tool.io.exporters import _safe_output_stem

        name = b"bad-\xff.png".decode("utf-8", "surrogateescape")
        stem = _safe_output_stem(name)
        assert stem == _safe_output_stem(name)  # deterministic
        assert stem.startswith("bad-.png-")


# ── safety guard ──────────────────────────────────────────────────────────────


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


# ── automatic palette sizing (max_colors="auto") ─────────────────────────────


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


# ── exporter output cap ──────────────────────────────────────────────────────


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


class TestOutputTruncation:
    def test_txt_note_and_cap(self, analyzer, tmp_path, monkeypatch):
        monkeypatch.setattr("color_analysis_tool.io.exporters.MAX_OUTPUT_COLORS", 2)
        analyzer.save_analysis(tmp_path, _multi_color_info(5))
        content = (tmp_path / "multi.png_analysis.txt").read_text()
        assert "truncated to the first 2 of 5 colors" in content
        assert "truncation=first 2 of 5 colors" in content
        assert content.count("Color #") == 2

    def test_json_truncated_from_key(self, analyzer, tmp_path, monkeypatch):
        monkeypatch.setattr("color_analysis_tool.io.exporters.MAX_OUTPUT_COLORS", 2)
        analyzer.save_analysis(tmp_path, _multi_color_info(5), output_format="json")
        data = json.loads((tmp_path / "multi.png_analysis.json").read_text())
        assert data["run_configuration"]["truncation"] == {"limit": 2, "original_count": 5}
        assert "truncated_from" not in data
        assert len(data["colors"]) == 2

    def test_json_no_key_when_under_cap(self, analyzer, tmp_path, monkeypatch):
        monkeypatch.setattr("color_analysis_tool.io.exporters.MAX_OUTPUT_COLORS", 10)
        analyzer.save_analysis(tmp_path, _multi_color_info(5), output_format="json")
        data = json.loads((tmp_path / "multi.png_analysis.json").read_text())
        assert data["run_configuration"]["truncation"] is None
        assert "truncated_from" not in data
        assert len(data["colors"]) == 5

    def test_css_notes_and_cap(self, analyzer, tmp_path, monkeypatch):
        monkeypatch.setattr("color_analysis_tool.io.exporters.MAX_OUTPUT_COLORS", 2)
        analyzer.save_analysis(tmp_path, _multi_color_info(5), output_format="css")
        css = (tmp_path / "multi.png_tokens.css").read_text()
        theme = (tmp_path / "multi.png_tailwind.css").read_text()
        tokens = json.loads((tmp_path / "multi.png_tokens.json").read_text())
        assert "truncated to the first 2 of 5 colors" in css
        assert "truncated to the first 2 of 5 colors" in theme
        assert tokens["$metadata"]["run_configuration"]["truncation"] == {
            "limit": 2,
            "original_count": 5,
        }
        assert "truncated_from" not in tokens["$metadata"]
        # 2 capped colors (hex + oklch each) + dominant (hex + oklch)
        assert css.count("--color-") == 6

    def test_default_cap_applies_at_1000(self, analyzer, tmp_path):
        # The built-in 1000-color cap guards output without any patching
        analyzer.save_analysis(tmp_path, _multi_color_info(1200), output_format="json")
        data = json.loads((tmp_path / "multi.png_analysis.json").read_text())
        assert data["run_configuration"]["truncation"] == {
            "limit": 1000,
            "original_count": 1200,
        }
        assert len(data["colors"]) == 1000


# ── palette extractors (v2) ────────────────────────────────────────────────────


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


# ── v2 output labels ───────────────────────────────────────────────────────────


class TestOutputLabels:
    def test_txt_uses_weight_label(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info)
        content = (tmp_path / "red.png_analysis.txt").read_text()
        assert "Weight: 100.0%" in content
        assert "Frequency" not in content

    def test_txt_labels_cmyk_profile(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info)
        content = (tmp_path / "red.png_analysis.txt").read_text()
        assert "CMYK (FOGRA39 (ISO Coated v2) [assumed])" in content

    def test_txt_records_run_configuration(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info)
        content = (tmp_path / "red.png_analysis.txt").read_text()
        assert (
            "Run Configuration: extractor=perceptual, harmony_engine=oklch, "
            "cmyk_method=icc, distance_metric=ciede2000, max_colors=auto, "
            "k=none, seed=0, truncation=none"
        ) in content

    def test_txt_records_cluster_count(self, analyzer, high_color_image, tmp_path):
        info = analyzer.analyze_image(high_color_image)
        assert info.run_configuration.k == 32
        analyzer.save_analysis(tmp_path, info)
        content = (tmp_path / "high_color.png_analysis.txt").read_text()
        assert "max_colors=auto, k=32, seed=0" in content

    def test_txt_contains_oklch(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info)
        content = (tmp_path / "red.png_analysis.txt").read_text()
        assert "OkLCh: oklch(0.628 0.2577 29.2339)" in content

    def test_txt_contains_wcag_and_apca(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info)
        content = (tmp_path / "red.png_analysis.txt").read_text()
        assert "Contrast on white: 4.0:1 (AA: no, AAA: no)" in content
        assert "Contrast on black: 5.25:1 (AA: yes, AAA: no)" in content
        assert "APCA Lc (experimental)" in content

    def test_css_contains_oklch_and_contrast_properties(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        content = (tmp_path / "red.png_tokens.css").read_text()
        assert "--color-1-oklch: oklch(" in content
        assert "--color-1-contrast-on-white: 4.0;" in content
        assert "--color-1-contrast-on-black: 5.25;" in content
        assert "--color-dominant-oklch: oklch(" in content

    def test_tokens_json_extensions(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        data = json.loads((tmp_path / "red.png_tokens.json").read_text())
        entry = data["palette"]["color-1"]
        extensions = entry["$extensions"]["com.color-analysis-tool"]
        assert extensions["oklch"].startswith("oklch(")
        assert extensions["wcag"]["on_white"]["ratio"] == pytest.approx(4.0, abs=0.01)
        assert extensions["apca"]["status"] == "experimental"


# ── contrast data flow through outputs ─────────────────────────────────────────


class TestContrastFlowThroughOutputs:
    """The non-dominant color's vs_dominant comparison must reach every format."""

    def test_vs_dominant_in_txt(self, analyzer, two_color_image, tmp_path):
        info = analyzer.analyze_image(two_color_image)
        analyzer.save_analysis(tmp_path, info)
        content = (tmp_path / "two_color.png_analysis.txt").read_text()
        assert "Contrast vs dominant: 2.15:1" in content

    def test_vs_dominant_in_json(self, analyzer, two_color_image, tmp_path):
        info = analyzer.analyze_image(two_color_image)
        analyzer.save_analysis(tmp_path, info, output_format="json")
        colors = json.loads((tmp_path / "two_color.png_analysis.json").read_text())["colors"]
        non_dominant = next(c for c in colors if c["rgb"] != list(info.dominant_color))
        vs_dominant = non_dominant["wcag"]["vs_dominant"]
        assert vs_dominant["ratio"] == pytest.approx(2.15, abs=0.01)
        assert set(vs_dominant.keys()) == {"ratio", "aa", "aaa"}

    def test_vs_dominant_in_tokens(self, analyzer, two_color_image, tmp_path):
        info = analyzer.analyze_image(two_color_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        data = json.loads((tmp_path / "two_color.png_tokens.json").read_text())
        entries = [
            t["$extensions"]["com.color-analysis-tool"]
            for k, t in data["palette"].items()
            if k != "color-dominant"
        ]
        assert any(e["wcag"]["vs_dominant"] is not None for e in entries)

    def test_threshold_safe_ratio_reaches_all_outputs(self, analyzer, tmp_path):
        img = Image.new("RGB", (10, 10), color=(0, 126, 183))
        path = tmp_path / "threshold.png"
        img.save(path)
        info = analyzer.analyze_image(path)
        analyzer.save_analysis(tmp_path, info)
        analyzer.save_analysis(tmp_path, info, output_format="json")
        analyzer.save_analysis(tmp_path, info, output_format="css")
        df = analyzer.save_analysis(tmp_path, info, output_format="dataframe")

        expected = {"ratio": 4.49, "aa": False, "aaa": False}
        txt = (tmp_path / "threshold.png_analysis.txt").read_text()
        assert "Contrast on white: 4.49:1 (AA: no, AAA: no)" in txt
        data = json.loads((tmp_path / "threshold.png_analysis.json").read_text())
        assert data["colors"][0]["wcag"]["on_white"] == expected
        css = (tmp_path / "threshold.png_tokens.css").read_text()
        assert "--color-1-contrast-on-white: 4.49;" in css
        tokens = json.loads((tmp_path / "threshold.png_tokens.json").read_text())
        extensions = tokens["palette"]["color-1"]["$extensions"]["com.color-analysis-tool"]
        assert extensions["wcag"]["on_white"] == expected
        assert df.loc[0, "wcag_on_white_ratio"] == 4.49
        assert bool(df.loc[0, "wcag_on_white_aa"]) is False
        assert bool(df.loc[0, "wcag_on_white_aaa"]) is False


class TestContrastNoneGuard:
    """A ColorInfo built without a contrast report (v1-style construction)
    must still render in every output format."""

    def test_txt_renders_without_contrast(self, analyzer, tmp_path):
        analyzer.save_analysis(tmp_path, _multi_color_info(3))
        content = (tmp_path / "multi.png_analysis.txt").read_text()
        assert "Contrast" not in content
        assert "Weight:" in content

    def test_json_renders_null_contrast(self, analyzer, tmp_path):
        analyzer.save_analysis(tmp_path, _multi_color_info(3), output_format="json")
        data = json.loads((tmp_path / "multi.png_analysis.json").read_text())
        assert data["colors"][0]["wcag"] is None
        assert data["colors"][0]["apca"] is None

    def test_css_renders_without_contrast_properties(self, analyzer, tmp_path):
        analyzer.save_analysis(tmp_path, _multi_color_info(3), output_format="css")
        css = (tmp_path / "multi.png_tokens.css").read_text()
        assert "--color-1:" in css
        assert "contrast-on" not in css
        tokens = json.loads((tmp_path / "multi.png_tokens.json").read_text())
        # OkLCh data survives even without a contrast report
        extensions = tokens["palette"]["color-1"]["$extensions"]["com.color-analysis-tool"]
        assert "oklch" in extensions
        assert "wcag" not in extensions
        assert "apca" not in extensions


# ── error contracts and engine branches ────────────────────────────────────────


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


# ── public-behavior regression locks ───────────────────────────────────────────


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


# ── run configuration provenance ───────────────────────────────────────────────


class TestRunConfiguration:
    def test_default_json_configuration(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        assert info.run_configuration == RunConfiguration()
        analyzer.save_analysis(tmp_path, info, output_format="json")
        config = json.loads((tmp_path / "red.png_analysis.json").read_text())["run_configuration"]
        conditions = color_spaces.SRGB_VIEWING_CONDITIONS
        assert config == {
            "extractor": "perceptual",
            "harmony_engine": "oklch",
            "cmyk_method": "icc",
            "distance_metric": "ciede2000",
            "cam16_viewing_conditions": {
                "xyz_white": [95.047, 100.0, 108.883],
                "l_adapting": conditions.l_adapting,
                "y_background": 20.0,
                "surround": {"f": 1.0, "c": 0.69, "n_c": 1.0},
                "discount_illuminant": True,
            },
            "max_colors": "auto",
            "k": None,
            "seed": 0,
            "merge_delta_e": 2.2,
            "sample_cap": 4096,
            "auto_palette_threshold": 256,
            "auto_palette_size": 32,
            "sort_order": "frequency",
            "truncation": None,
        }

    def test_explicit_options_in_json_configuration(self, analyzer, high_color_image, tmp_path):
        info = analyzer.analyze_image(
            high_color_image,
            max_colors=8,
            sort_by="hue",
            extractor="legacy",
            harmony_engine="hsv_legacy",
            cmyk_method="device_naive",
        )
        analyzer.save_analysis(tmp_path, info, output_format="json")
        config = json.loads((tmp_path / "high_color.png_analysis.json").read_text())[
            "run_configuration"
        ]
        assert config["extractor"] == "legacy"
        assert config["harmony_engine"] == "hsv_legacy"
        assert config["cmyk_method"] == "device_naive"
        assert config["max_colors"] == 8
        assert config["k"] is None
        assert config["sort_order"] == "hue"
        assert config["truncation"] is None

    def test_k_reflects_perceptual_clustering(self, analyzer, high_color_image):
        auto = analyzer.analyze_image(high_color_image)
        assert auto.run_configuration.max_colors == "auto"
        assert auto.run_configuration.k == 32
        explicit = analyzer.analyze_image(high_color_image, max_colors=8)
        assert explicit.run_configuration.max_colors == 8
        assert explicit.run_configuration.k == 8
        unbounded = analyzer.analyze_image(high_color_image, max_colors=0)
        assert unbounded.run_configuration.k is None

    def test_k_none_when_clustering_skipped(self, analyzer, two_color_image, high_color_image):
        low_explicit = analyzer.analyze_image(two_color_image, max_colors=5)
        assert low_explicit.run_configuration.k is None
        legacy = analyzer.analyze_image(high_color_image, extractor="legacy", max_colors=8)
        assert legacy.run_configuration.k is None

    def test_run_configuration_to_dict_includes_truncation(self):
        config = RunConfiguration(
            sort_order="hue",
            truncation=TruncationRecord(limit=1000, original_count=1500),
        )
        data = config.to_dict()
        assert data["sort_order"] == "hue"
        assert data["truncation"] == {"limit": 1000, "original_count": 1500}

    def test_explicit_profile_json_matches_schema(self, analyzer, red_image, tmp_path):
        profile = tmp_path / "working-srgb.icc"
        profile_bytes = srgb_profile_bytes()
        profile.write_bytes(profile_bytes)
        info = analyzer.analyze_image(red_image, input_profile=profile)
        analyzer.save_analysis(tmp_path, info, output_format="json")
        data = json.loads((tmp_path / "red.png_analysis.json").read_text())
        assert data["input_profile"] == {
            "display_name": "working-srgb.icc",
            "source": "explicit",
            "sha256": sha256_bytes(profile_bytes),
        }
        schema = json.loads(
            resources.files("color_analysis_tool")
            .joinpath("schemas/analysis-v2.json")
            .read_text(encoding="utf-8")
        )
        jsonschema.validate(data, schema)

    def test_legacy_v1_schema_validates_v1_documents(self):
        v1_schema = json.loads(
            resources.files("color_analysis_tool")
            .joinpath("schemas/analysis-v1.json")
            .read_text(encoding="utf-8")
        )
        v2_schema = json.loads(
            resources.files("color_analysis_tool")
            .joinpath("schemas/analysis-v2.json")
            .read_text(encoding="utf-8")
        )
        document = {
            "schema_version": "1.0",
            "software_version": "3.4.0",
            "filename": "legacy.png",
            "dimensions": {"width": 1, "height": 1},
            "format": "PNG",
            "sorted_by": "frequency",
            "cmyk_profile": "FOGRA39 (ISO Coated v2)",
            "input_profile": "sRGB",
            "dominant_color": [255, 0, 0],
            "colors": [],
            "truncated_from": 5,
        }
        jsonschema.validate(document, v1_schema)
        assert not jsonschema.Draft202012Validator(v2_schema).is_valid(document)

    def test_cmyk_profile_record_device_naive(self, tmp_path):
        record = cmyk_profile_record(method="device_naive", profile=tmp_path / "missing.icc")
        assert record == ProfileRecord("device_naive formula, no ICC profile", "assumed", None)

    def test_cmyk_profile_record_rejects_unknown_method(self):
        with pytest.raises(ValueError, match="method"):
            cmyk_profile_record(method="magic")

    def test_profile_record_rejects_unknown_source(self):
        with pytest.raises(ValueError, match="source"):
            ProfileRecord("sRGB", "guessed")

    @pytest.mark.parametrize("digest", ["ABC", "A" * 64, "0" * 63, "g" * 64])
    def test_profile_record_rejects_malformed_sha256(self, digest):
        with pytest.raises(ValueError, match="sha256"):
            ProfileRecord("sRGB", "explicit", digest)


# ── branch coverage gap closures ───────────────────────────────────────────────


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
