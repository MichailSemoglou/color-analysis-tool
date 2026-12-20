"""Profile and run-configuration provenance tests."""

import json
from importlib import resources

import jsonschema
import pytest
from PIL import Image, ImageCms

try:
    import pandas as pd
except ImportError:
    pd = None

from color_analysis_tool import (
    ProfileRecord,
    RunConfiguration,
    TruncationRecord,
    color_spaces,
)
from color_analysis_tool.color_spaces.converter import cmyk_profile_record
from color_analysis_tool.provenance import clean_profile_name

from .helpers import (
    bundled_profile_digest,
    bundled_profile_path,
    sha256_bytes,
    srgb_profile_bytes,
)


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
