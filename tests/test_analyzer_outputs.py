"""Output formatting, rollback, and checksum tests."""

import json
import os
import stat
import sys
from dataclasses import replace
from importlib import resources
from pathlib import Path

import jsonschema
import pytest
from PIL import Image

try:
    import pandas as pd
except ImportError:
    pd = None

from color_analysis_tool import (
    ProfileRecord,
    __version__,
)
from color_analysis_tool.accessibility import (
    APCA_STATUS,
    WCAG_AA_NORMAL,
    WCAG_AAA_NORMAL,
    WCAG_SCOPE_NORMAL_TEXT,
)
from color_analysis_tool.analyzer import (
    ColorConverter,
    ColorInfo,
    ImageInfo,
    RunConfiguration,
)
from color_analysis_tool.harmonics.harmony import HARMONY_ENGINE_LABELS
from color_analysis_tool.provenance import (
    ANALYSIS_ASSUMPTIONS,
    ANALYSIS_LIMITATIONS,
    TruncationRecord,
    analysis_assumptions,
)

from .analyzer_support import (
    _multi_color_info,
)
from .helpers import (
    bundled_profile_digest,
    sha256_bytes,
)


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
            assert data["limitations"] == list(ANALYSIS_LIMITATIONS)
            assert data["assumptions"] == list(ANALYSIS_ASSUMPTIONS)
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
        assert set(on_white.keys()) == {
            "ratio",
            "background",
            "scope",
            "thresholds",
            "aa",
            "aaa",
        }
        assert on_white["ratio"] == pytest.approx(4.0, abs=0.01)
        assert on_white["background"] == "white"
        assert on_white["scope"] == WCAG_SCOPE_NORMAL_TEXT
        assert on_white["thresholds"] == {"aa": WCAG_AA_NORMAL, "aaa": WCAG_AAA_NORMAL}
        assert on_white["aa"] is False
        assert on_white["aaa"] is False
        on_black = color["wcag"]["on_black"]
        assert on_black["background"] == "black"
        assert on_black["scope"] == WCAG_SCOPE_NORMAL_TEXT
        assert on_black["aa"] is True
        assert on_black["aaa"] is False
        # The analyzed color is the dominant color: no self-comparison
        assert color["wcag"]["vs_dominant"] is None
        assert color["apca"]["status"] == APCA_STATUS
        assert isinstance(color["apca"]["on_white"], float)
        assert data["limitations"] == list(ANALYSIS_LIMITATIONS)
        assert data["assumptions"] == list(ANALYSIS_ASSUMPTIONS)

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

    def test_json_records_visible_alpha_policy(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="json")
        data = json.loads((tmp_path / "red.png_analysis.json").read_text())
        config = data["run_configuration"]
        assert config["alpha_policy"] == "visible"
        assert config["background"] is None
        assert data["assumptions"] == list(ANALYSIS_ASSUMPTIONS)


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

    def test_css_states_wcag_scope_in_header_comment(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        content = (tmp_path / "red.png_tokens.css").read_text()
        assert (
            "/* WCAG ratios: normal text scope vs white/black "
            "(AA 4.5:1, AAA 7.0:1); large text and non-text not evaluated */"
        ) in content

    def test_css_headers_record_visible_alpha_policy(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        note = "/* Alpha policy: visible (raw RGB for nonzero alpha); background: none */"
        assert note in (tmp_path / "red.png_tokens.css").read_text()
        assert note in (tmp_path / "red.png_tailwind.css").read_text()
        data = json.loads((tmp_path / "red.png_tokens.json").read_text())
        config = data["$metadata"]["run_configuration"]
        assert config["alpha_policy"] == "visible"
        assert config["background"] is None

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


@pytest.mark.skipif(pd is None, reason="pandas is not installed")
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
        "wcag_scope",
        "wcag_aa_threshold",
        "wcag_aaa_threshold",
        "wcag_on_white_ratio",
        "wcag_on_white_aa",
        "wcag_on_white_aaa",
        "wcag_on_black_ratio",
        "wcag_on_black_aa",
        "wcag_on_black_aaa",
        "wcag_vs_dominant_ratio",
        "wcag_vs_dominant_aa",
        "wcag_vs_dominant_aaa",
        "apca_status",
        "apca_on_white",
        "apca_on_black",
        "alpha_policy",
        "background",
    ]

    def test_returns_dataframe_with_expected_shape(self, analyzer, two_color_image, tmp_path):
        info = analyzer.analyze_image(two_color_image)
        result = analyzer.save_analysis(tmp_path, info, output_format="dataframe")
        assert isinstance(result, pd.DataFrame)
        assert result.shape == (2, 38)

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
        assert row["wcag_scope"] == WCAG_SCOPE_NORMAL_TEXT
        assert row["wcag_aa_threshold"] == WCAG_AA_NORMAL
        assert row["wcag_aaa_threshold"] == WCAG_AAA_NORMAL
        assert row["wcag_on_white_ratio"] == pytest.approx(4.0, abs=0.01)
        assert not row["wcag_on_white_aa"]
        assert not row["wcag_on_white_aaa"]
        assert row["apca_status"] == APCA_STATUS
        assert row["apca_on_white"] == pytest.approx(color.contrast.on_white.apca_lc)
        assert pd.isna(row["wcag_vs_dominant_ratio"])
        assert row["alpha_policy"] == "visible"
        assert row["background"] is None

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
        assert config["alpha_policy"] == "visible"
        assert config["background"] is None
        assert config["max_pixels"] is None
        assert config["max_memory_mb"] is None
        assert config["time_budget_seconds"] is None
        assert config["analysis_truncation"] is None
        assert config["allow_large_images"] is False
        assert isinstance(info.run_configuration, RunConfiguration)
        assert attrs["limitations"] == list(ANALYSIS_LIMITATIONS)
        assert attrs["assumptions"] == list(ANALYSIS_ASSUMPTIONS)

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
        assert len(contrast_columns) == 15
        assert {"wcag_scope", "wcag_aa_threshold", "wcag_aaa_threshold", "apca_status"} <= set(
            contrast_columns
        )
        assert result[contrast_columns].isna().all().all()

    def test_returns_all_rows_beyond_file_export_cap(self, analyzer, tmp_path):
        result = analyzer.save_analysis(
            tmp_path, _multi_color_info(1001), output_format="dataframe"
        )
        assert result.shape == (1001, len(self.EXPECTED_COLUMNS))


class TestMissingPandas:
    def test_missing_pandas_raises_import_error(self, analyzer, red_image, tmp_path, monkeypatch):
        info = analyzer.analyze_image(red_image)
        monkeypatch.setitem(sys.modules, "pandas", None)
        with pytest.raises(ImportError, match="pandas"):
            analyzer.save_analysis(tmp_path, info, output_format="dataframe")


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
        checksums = exporters._write_texts_atomic([(target, "a\nb\r\nc\n")])
        assert target.read_bytes() == b"a\nb\r\nc\n"
        assert checksums == {target: sha256_bytes(b"a\nb\r\nc\n")}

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
    def test_replace_does_not_require_read_permission(self, tmp_path):
        from color_analysis_tool.io import exporters

        target = tmp_path / "write-only.txt"
        target.write_text("previous contents", encoding="utf-8")
        target.chmod(0o200)

        exporters._write_texts_atomic([(target, "replacement contents")])

        assert stat.S_IMODE(target.stat().st_mode) == 0o200
        target.chmod(0o600)
        assert target.read_text(encoding="utf-8") == "replacement contents"
        assert not any(path.suffix == ".tmp" for path in tmp_path.iterdir())

    def test_rollback_failure_preserves_recovery_and_initial_error(
        self, tmp_path, monkeypatch, caplog
    ):
        from color_analysis_tool.io import exporters

        targets = [tmp_path / name for name in ("a.txt", "b.txt", "c.txt")]
        for target in targets:
            target.write_text(f"original {target.name}", encoding="utf-8")
        real_replace = exporters.os.replace
        failing_replacement = targets[2]
        failing_restoration = targets[1]

        def failing_replace(src, dst):
            if dst == failing_replacement:
                raise OSError("initial replace failure")
            if dst == failing_restoration and Path(src).name.startswith(exporters._RECOVERY_PREFIX):
                raise OSError("simulated recovery failure")
            real_replace(src, dst)

        monkeypatch.setattr(exporters.os, "replace", failing_replace)
        with pytest.raises(OSError, match="initial replace failure"):
            exporters._write_texts_atomic(
                [(target, f"replacement {target.name}") for target in targets]
            )

        recovery = list(tmp_path.glob(f"{exporters._RECOVERY_PREFIX}*.tmp"))
        assert len(recovery) == 1
        assert recovery[0].read_text(encoding="utf-8") == "original b.txt"
        assert targets[0].read_text(encoding="utf-8") == "original a.txt"
        assert targets[1].read_text(encoding="utf-8") == "replacement b.txt"
        assert targets[2].read_text(encoding="utf-8") == "original c.txt"
        assert str(recovery[0]) in caplog.text
        assert "simulated recovery failure" in caplog.text
        recovery[0].unlink()

    def test_recovery_link_retries_on_existing_temp_file(self, tmp_path, monkeypatch):
        from color_analysis_tool.io import exporters

        target = tmp_path / "report.txt"
        target.write_text("original", encoding="utf-8")
        candidates = iter(("collision", "unique"))
        monkeypatch.setattr(exporters.secrets, "token_hex", lambda _n: next(candidates))
        collision = tmp_path / f"{exporters._RECOVERY_PREFIX}collision{exporters._STAGING_SUFFIX}"
        collision.write_text("existing", encoding="utf-8")

        recovery = exporters._create_recovery_link(target)

        expected = tmp_path / f"{exporters._RECOVERY_PREFIX}unique{exporters._STAGING_SUFFIX}"
        assert recovery == str(expected)
        assert expected.read_text(encoding="utf-8") == "original"
        expected.unlink()

    def test_rollback_reports_new_file_cleanup_failure(self, tmp_path, monkeypatch, caplog):
        from color_analysis_tool.io import exporters

        target = tmp_path / "new.txt"

        def fail_restore(_target, _recovery_path):
            raise OSError("simulated cleanup failure")

        monkeypatch.setattr(exporters, "_restore_original", fail_restore)
        preserved = exporters._rollback_replaced([target], {target: None})

        assert preserved == set()
        assert str(target) in caplog.text
        assert "simulated cleanup failure" in caplog.text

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

    @pytest.mark.parametrize("exception_type", [OSError, KeyboardInterrupt])
    def test_failed_replace_leaves_no_partial_css_bundle(
        self, analyzer, red_image, tmp_path, monkeypatch, exception_type
    ):
        info = analyzer.analyze_image(red_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        names = (
            "red.png_tokens.css",
            "red.png_tokens.json",
            "red.png_tailwind.css",
        )
        expected = {}
        modes = {}
        for index, name in enumerate(names):
            path = tmp_path / name
            expected[name] = f"previous {name}\n".encode()
            path.write_bytes(expected[name])
            modes[name] = (0o600, 0o640, 0o604)[index]
            if os.name != "nt":
                path.chmod(modes[name])

        real_replace = os.replace
        failing_target = tmp_path / "red.png_tokens.json"

        def failing_replace(src, dst):
            if dst == failing_target:
                raise exception_type("simulated replace failure")
            real_replace(src, dst)

        monkeypatch.setattr("color_analysis_tool.io.exporters.os.replace", failing_replace)
        with pytest.raises(exception_type, match="simulated replace failure"):
            analyzer.save_analysis(tmp_path, info, output_format="css")

        for name in names:
            assert (tmp_path / name).read_bytes() == expected[name]
            if os.name != "nt":
                assert stat.S_IMODE((tmp_path / name).stat().st_mode) == modes[name]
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

        # Three staged outputs and three recovery links exist before replacement
        assert len(observed["temp_files"]) == 6
        assert observed["targets"] == {name: f"previous {name}" for name in names}
        assert not any(p.suffix == ".tmp" for p in tmp_path.iterdir())
        assert (tmp_path / "red.png_tokens.css").read_text().startswith("/* Color palette")

    def test_mid_bundle_replace_failure_cleans_staged_files(
        self, analyzer, red_image, tmp_path, monkeypatch
    ):
        from color_analysis_tool.io import exporters

        info = analyzer.analyze_image(red_image)
        names = (
            "red.png_tokens.css",
            "red.png_tokens.json",
            "red.png_tailwind.css",
        )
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
        assert all(not (tmp_path / name).exists() for name in names)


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
            "cmyk_method=icc, distance_metric=ciede2000, alpha_policy=visible, "
            "background=none, max_colors=auto, k=none, seed=0, truncation=none, "
            "max_pixels=none, max_memory_mb=none, time_budget_seconds=none, "
            "analysis_truncation=none, allow_large_images=False"
        ) in content

    def test_txt_records_budgets_and_analysis_truncation(self, analyzer, red_image, tmp_path):
        info = analyzer.analyze_image(red_image)
        info.run_configuration = replace(
            info.run_configuration,
            max_pixels=100,
            max_memory_mb=2,
            time_budget_seconds=5.0,
            analysis_truncation=TruncationRecord(limit=2, original_count=3),
            allow_large_images=True,
        )
        analyzer.save_analysis(tmp_path, info)
        content = (tmp_path / "red.png_analysis.txt").read_text()
        assert (
            "max_pixels=100, max_memory_mb=2, time_budget_seconds=5.0, "
            "analysis_truncation=most frequent 2 of 3 colors, allow_large_images=True"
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
        assert (
            "Contrast on white (normal text; AA threshold 4.5:1, AAA threshold 7.0:1): "
            "4.0:1 (AA: no, AAA: no)"
        ) in content
        assert (
            "Contrast on black (normal text; AA threshold 4.5:1, AAA threshold 7.0:1): "
            "5.25:1 (AA: yes, AAA: no)"
        ) in content
        assert f"APCA Lc ({APCA_STATUS}):" in content

    @pytest.mark.parametrize(
        ("engine", "label"),
        [
            ("oklch", "fixed-offset OkLCh hue rotation"),
            ("hsv_legacy", "v1 HSV hue rotation"),
        ],
    )
    def test_txt_labels_harmony_candidates_with_engine(
        self, analyzer, red_image, tmp_path, engine, label
    ):
        info = analyzer.analyze_image(red_image, harmony_engine=engine)
        analyzer.save_analysis(tmp_path, info)
        content = (tmp_path / "red.png_analysis.txt").read_text()
        assert f"  Harmony Candidates ({label}):" in content
        assert "Color Harmonies:" not in content

    def test_harmony_engine_labels_cover_supported_engines(self):
        from color_analysis_tool.harmonics.harmony import ColorHarmony

        assert set(HARMONY_ENGINE_LABELS) == ColorHarmony.VALID_ENGINES
        assert HARMONY_ENGINE_LABELS == {
            "oklch": "fixed-offset OkLCh hue rotation",
            "hsv_legacy": "v1 HSV hue rotation",
        }

    def test_txt_uses_fallback_harmony_engine_label_for_hand_built_configuration(
        self, analyzer, tmp_path
    ):
        rgb = (255, 0, 0)
        color = ColorInfo(
            rgb=rgb,
            hex=ColorConverter.rgb_to_hex(rgb),
            cmyk=ColorConverter.rgb_to_cmyk(*rgb),
            weight=100.0,
            oklch=ColorConverter.rgb_to_oklch(rgb),
            harmonies={"complementary": [(0, 255, 255)]},
        )
        info = ImageInfo(
            filename="custom.png",
            dimensions=(5, 5),
            format="PNG",
            colors=[color],
            dominant_color=rgb,
            run_configuration=RunConfiguration(harmony_engine="custom_engine"),
        )
        analyzer.save_analysis(tmp_path, info)
        content = (tmp_path / "custom.png_analysis.txt").read_text()
        assert "  Harmony Candidates (custom_engine):" in content
        assert "harmony_engine=custom_engine" in content

        analyzer.save_analysis(tmp_path, info, output_format="json")
        data = json.loads((tmp_path / "custom.png_analysis.json").read_text())
        assert data["run_configuration"]["harmony_engine"] == "custom_engine"
        assert data["colors"][0]["harmonies"] == {"complementary": [[0, 255, 255]]}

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
        on_white = extensions["wcag"]["on_white"]
        assert on_white["ratio"] == pytest.approx(4.0, abs=0.01)
        assert on_white["background"] == "white"
        assert on_white["scope"] == WCAG_SCOPE_NORMAL_TEXT
        assert on_white["thresholds"] == {"aa": WCAG_AA_NORMAL, "aaa": WCAG_AAA_NORMAL}
        assert extensions["apca"]["status"] == APCA_STATUS
        assert data["$metadata"]["limitations"] == list(ANALYSIS_LIMITATIONS)
        assert data["$metadata"]["assumptions"] == list(ANALYSIS_ASSUMPTIONS)


class TestContrastFlowThroughOutputs:
    """The non-dominant color's vs_dominant comparison must reach every format."""

    def test_vs_dominant_in_txt(self, analyzer, two_color_image, tmp_path):
        info = analyzer.analyze_image(two_color_image)
        analyzer.save_analysis(tmp_path, info)
        content = (tmp_path / "two_color.png_analysis.txt").read_text()
        r, g, b = info.dominant_color
        assert (
            f"Contrast vs dominant RGB({r}, {g}, {b}) "
            "(normal text; AA threshold 4.5:1, AAA threshold 7.0:1): "
            "2.15:1 (AA: no, AAA: no)"
        ) in content

    def test_vs_dominant_in_json(self, analyzer, two_color_image, tmp_path):
        info = analyzer.analyze_image(two_color_image)
        analyzer.save_analysis(tmp_path, info, output_format="json")
        colors = json.loads((tmp_path / "two_color.png_analysis.json").read_text())["colors"]
        non_dominant = next(c for c in colors if c["rgb"] != list(info.dominant_color))
        vs_dominant = non_dominant["wcag"]["vs_dominant"]
        assert set(vs_dominant.keys()) == {
            "ratio",
            "background",
            "scope",
            "thresholds",
            "aa",
            "aaa",
        }
        assert vs_dominant["ratio"] == pytest.approx(2.15, abs=0.01)
        assert vs_dominant["background"] == "dominant_color"
        assert vs_dominant["scope"] == WCAG_SCOPE_NORMAL_TEXT
        assert vs_dominant["thresholds"] == {"aa": WCAG_AA_NORMAL, "aaa": WCAG_AAA_NORMAL}

    @pytest.mark.parametrize("dominant", [(255, 255, 255), (0, 0, 0)])
    def test_vs_dominant_background_label_with_neutral_dominant(self, analyzer, tmp_path, dominant):
        img = Image.new("RGB", (10, 10), color=dominant)
        img.paste((255, 0, 0), (0, 6, 10, 10))
        path = tmp_path / "neutral_dominant.png"
        img.save(path)
        info = analyzer.analyze_image(path)
        assert info.dominant_color == dominant

        analyzer.save_analysis(tmp_path, info, output_format="json")
        colors = json.loads((tmp_path / "neutral_dominant.png_analysis.json").read_text())["colors"]
        non_dominant = next(c for c in colors if c["rgb"] != list(dominant))
        wcag = non_dominant["wcag"]
        assert wcag["vs_dominant"]["background"] == "dominant_color"
        assert wcag["on_white"]["background"] == "white"
        assert wcag["on_black"]["background"] == "black"

    def test_vs_dominant_in_tokens(self, analyzer, two_color_image, tmp_path):
        info = analyzer.analyze_image(two_color_image)
        analyzer.save_analysis(tmp_path, info, output_format="css")
        data = json.loads((tmp_path / "two_color.png_tokens.json").read_text())
        entries = [
            t["$extensions"]["com.color-analysis-tool"]
            for k, t in data["palette"].items()
            if k != "color-dominant"
        ]
        vs_dominant_entries = [
            e["wcag"]["vs_dominant"] for e in entries if e["wcag"]["vs_dominant"] is not None
        ]
        assert len(vs_dominant_entries) == 1
        assert vs_dominant_entries[0]["background"] == "dominant_color"

    @pytest.mark.skipif(pd is None, reason="pandas is not installed")
    def test_threshold_safe_ratio_reaches_all_outputs(self, analyzer, tmp_path):
        img = Image.new("RGB", (10, 10), color=(0, 126, 183))
        path = tmp_path / "threshold.png"
        img.save(path)
        info = analyzer.analyze_image(path)
        analyzer.save_analysis(tmp_path, info)
        analyzer.save_analysis(tmp_path, info, output_format="json")
        analyzer.save_analysis(tmp_path, info, output_format="css")
        df = analyzer.save_analysis(tmp_path, info, output_format="dataframe")

        expected = {
            "ratio": 4.49,
            "background": "white",
            "scope": WCAG_SCOPE_NORMAL_TEXT,
            "thresholds": {"aa": WCAG_AA_NORMAL, "aaa": WCAG_AAA_NORMAL},
            "aa": False,
            "aaa": False,
        }
        txt = (tmp_path / "threshold.png_analysis.txt").read_text()
        assert (
            "Contrast on white (normal text; AA threshold 4.5:1, AAA threshold 7.0:1): "
            "4.49:1 (AA: no, AAA: no)"
        ) in txt
        data = json.loads((tmp_path / "threshold.png_analysis.json").read_text())
        assert data["colors"][0]["wcag"]["on_white"] == expected
        css = (tmp_path / "threshold.png_tokens.css").read_text()
        assert "--color-1-contrast-on-white: 4.49;" in css
        tokens = json.loads((tmp_path / "threshold.png_tokens.json").read_text())
        extensions = tokens["palette"]["color-1"]["$extensions"]["com.color-analysis-tool"]
        assert extensions["wcag"]["on_white"] == expected
        assert df.loc[0, "wcag_scope"] == WCAG_SCOPE_NORMAL_TEXT
        assert df.loc[0, "wcag_aa_threshold"] == WCAG_AA_NORMAL
        assert df.loc[0, "wcag_aaa_threshold"] == WCAG_AAA_NORMAL
        assert df.loc[0, "wcag_on_white_ratio"] == 4.49
        assert bool(df.loc[0, "wcag_on_white_aa"]) is False
        assert bool(df.loc[0, "wcag_on_white_aaa"]) is False
        assert df.loc[0, "apca_status"] == APCA_STATUS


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
        assert data["limitations"] == list(ANALYSIS_LIMITATIONS)
        assert data["assumptions"] == list(ANALYSIS_ASSUMPTIONS)
        schema = json.loads(
            resources.files("color_analysis_tool")
            .joinpath("schemas/analysis-v2.json")
            .read_text(encoding="utf-8")
        )
        jsonschema.validate(data, schema)

    def test_css_renders_without_contrast_properties(self, analyzer, tmp_path):
        analyzer.save_analysis(tmp_path, _multi_color_info(3), output_format="css")
        css = (tmp_path / "multi.png_tokens.css").read_text()
        assert "--color-1:" in css
        assert "contrast-on" not in css
        assert (
            "/* WCAG ratios: normal text scope vs white/black "
            "(AA 4.5:1, AAA 7.0:1); large text and non-text not evaluated */"
        ) in css
        tokens = json.loads((tmp_path / "multi.png_tokens.json").read_text())
        # OkLCh data survives even without a contrast report
        extensions = tokens["palette"]["color-1"]["$extensions"]["com.color-analysis-tool"]
        assert "oklch" in extensions
        assert "wcag" not in extensions
        assert "apca" not in extensions
        assert tokens["$metadata"]["limitations"] == list(ANALYSIS_LIMITATIONS)
        assert tokens["$metadata"]["assumptions"] == list(ANALYSIS_ASSUMPTIONS)

    @pytest.mark.skipif(pd is None, reason="pandas is not installed")
    def test_dataframe_renders_null_contrast_columns(self, analyzer, tmp_path):
        result = analyzer.save_analysis(tmp_path, _multi_color_info(3), output_format="dataframe")
        contrast_columns = [
            column for column in result.columns if column.startswith(("wcag_", "apca_"))
        ]
        assert len(contrast_columns) == 15
        assert {"wcag_scope", "wcag_aa_threshold", "wcag_aaa_threshold", "apca_status"} <= set(
            contrast_columns
        )
        assert result[contrast_columns].isna().all().all()
        assert result.attrs["limitations"] == list(ANALYSIS_LIMITATIONS)
        assert result.attrs["assumptions"] == list(ANALYSIS_ASSUMPTIONS)


class TestCompositeAlphaOutputs:
    """Composite alpha policy must reach every output format consistently."""

    @staticmethod
    def _semi_blue(tmp_path):
        # 25 pixels of blue at alpha 128 composite over #ffffff to #7f7fff.
        path = tmp_path / "semi_blue.png"
        Image.new("RGBA", (5, 5), color=(0, 0, 255, 128)).save(path)
        return path

    def test_txt_records_composite_policy_and_values(self, analyzer, tmp_path):
        info = analyzer.analyze_image(
            self._semi_blue(tmp_path), alpha_policy="composite", background="FFF"
        )
        assert info.run_configuration.alpha_policy == "composite"
        assert info.run_configuration.background == "#ffffff"
        analyzer.save_analysis(tmp_path, info)
        content = (tmp_path / "semi_blue.png_analysis.txt").read_text()
        assert "alpha_policy=composite, background=#ffffff, max_colors=auto" in content
        assert "Dominant Color: RGB(127, 127, 255)" in content
        assert "  RGB: (127, 127, 255)" in content
        assert "  HEX: #7f7fff" in content
        assert (
            "Contrast on white (normal text; AA threshold 4.5:1, AAA threshold 7.0:1): "
            "3.29:1 (AA: no, AAA: no)"
        ) in content
        assert (
            "Contrast on black (normal text; AA threshold 4.5:1, AAA threshold 7.0:1): "
            "6.38:1 (AA: yes, AAA: no)"
        ) in content
        assert f"APCA Lc ({APCA_STATUS}): on white 60.0, on black -41.7" in content

    def test_json_records_composite_policy_and_contrast(self, analyzer, tmp_path):
        info = analyzer.analyze_image(
            self._semi_blue(tmp_path), alpha_policy="composite", background="FFF"
        )
        analyzer.save_analysis(tmp_path, info, output_format="json")
        data = json.loads((tmp_path / "semi_blue.png_analysis.json").read_text())
        config = data["run_configuration"]
        assert config["alpha_policy"] == "composite"
        assert config["background"] == "#ffffff"
        assert data["limitations"] == list(ANALYSIS_LIMITATIONS)
        assert data["assumptions"] == list(analysis_assumptions("composite", "#ffffff"))
        assert (
            "Fully transparent pixels are excluded. Pixels with any nonzero alpha are "
            "composited over the declared background #ffffff before palette weighting "
            "and contrast."
        ) in data["assumptions"]
        color = data["colors"][0]
        assert color["rgb"] == [127, 127, 255]
        assert color["hex"] == "#7f7fff"
        assert color["weight"] == 100.0
        on_white = color["wcag"]["on_white"]
        assert on_white["ratio"] == pytest.approx(3.29, abs=0.01)
        assert on_white["aa"] is False
        assert on_white["aaa"] is False
        on_black = color["wcag"]["on_black"]
        assert on_black["ratio"] == pytest.approx(6.38, abs=0.01)
        assert on_black["aa"] is True
        assert on_black["aaa"] is False
        assert color["apca"]["on_white"] == pytest.approx(60.0, abs=0.1)
        assert color["apca"]["on_black"] == pytest.approx(-41.7, abs=0.1)
        schema = json.loads(
            resources.files("color_analysis_tool")
            .joinpath("schemas/analysis-v2.json")
            .read_text(encoding="utf-8")
        )
        jsonschema.validate(data, schema)

    def test_css_and_tokens_record_composite_policy(self, analyzer, tmp_path):
        info = analyzer.analyze_image(
            self._semi_blue(tmp_path), alpha_policy="composite", background="FFF"
        )
        analyzer.save_analysis(tmp_path, info, output_format="css")
        note = "/* Alpha policy: composite over #ffffff before weighting and contrast */"
        css = (tmp_path / "semi_blue.png_tokens.css").read_text()
        tailwind = (tmp_path / "semi_blue.png_tailwind.css").read_text()
        assert note in css
        assert note in tailwind
        assert "--color-1: #7f7fff;  /* RGB(127, 127, 255) | 100.0% */" in css
        assert "--color-1-contrast-on-white: 3.29;" in css
        assert "--color-1-contrast-on-black: 6.38;" in css
        tokens = json.loads((tmp_path / "semi_blue.png_tokens.json").read_text())
        metadata = tokens["$metadata"]
        assert metadata["run_configuration"]["alpha_policy"] == "composite"
        assert metadata["run_configuration"]["background"] == "#ffffff"
        assert metadata["limitations"] == list(ANALYSIS_LIMITATIONS)
        assert metadata["assumptions"] == list(analysis_assumptions("composite", "#ffffff"))
        entry = tokens["palette"]["color-1"]
        assert entry["$value"] == "#7f7fff"
        extensions = entry["$extensions"]["com.color-analysis-tool"]
        assert extensions["wcag"]["on_white"]["ratio"] == pytest.approx(3.29, abs=0.01)
        assert extensions["wcag"]["on_white"]["aa"] is False
        assert extensions["wcag"]["on_black"]["ratio"] == pytest.approx(6.38, abs=0.01)
        assert extensions["wcag"]["on_black"]["aa"] is True
        assert extensions["apca"]["on_white"] == pytest.approx(60.0, abs=0.1)
        assert extensions["apca"]["on_black"] == pytest.approx(-41.7, abs=0.1)

    @pytest.mark.skipif(pd is None, reason="pandas is not installed")
    def test_dataframe_records_composite_policy_and_contrast(self, analyzer, tmp_path):
        info = analyzer.analyze_image(
            self._semi_blue(tmp_path), alpha_policy="composite", background="FFF"
        )
        result = analyzer.save_analysis(tmp_path, info, output_format="dataframe")
        assert result.shape == (1, 38)
        row = result.iloc[0]
        assert row["hex"] == "#7f7fff"
        assert (row["rgb_r"], row["rgb_g"], row["rgb_b"]) == (127, 127, 255)
        assert row["weight"] == 100.0
        assert row["wcag_on_white_ratio"] == pytest.approx(3.29, abs=0.01)
        assert bool(row["wcag_on_white_aa"]) is False
        assert row["wcag_on_black_ratio"] == pytest.approx(6.38, abs=0.01)
        assert bool(row["wcag_on_black_aa"]) is True
        assert row["apca_on_white"] == pytest.approx(60.0, abs=0.1)
        assert row["apca_on_black"] == pytest.approx(-41.7, abs=0.1)
        assert row["alpha_policy"] == "composite"
        assert row["background"] == "#ffffff"
        config = result.attrs["run_configuration"]
        assert config["alpha_policy"] == "composite"
        assert config["background"] == "#ffffff"
        assert result.attrs["limitations"] == list(ANALYSIS_LIMITATIONS)
        assert result.attrs["assumptions"] == list(analysis_assumptions("composite", "#ffffff"))
