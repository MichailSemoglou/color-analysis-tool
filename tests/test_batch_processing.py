"""Batch outcome, manifest, and symlink tests."""

import json
import logging
from importlib import resources

import jsonschema
import pytest
from PIL import Image

try:
    import pandas as pd
except ImportError:
    pd = None

from color_analysis_tool import (
    __version__,
)
from color_analysis_tool.analyzer import (
    ImageAnalyzer,
)
from color_analysis_tool.provenance import (
    ANALYSIS_ASSUMPTIONS,
    ANALYSIS_LIMITATIONS,
    analysis_assumptions,
)

from .analyzer_support import (
    _symlink_or_skip,
    _validated_manifest,
    _webp_vp8x_header,
)
from .helpers import (
    sha256_bytes,
)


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
        assert (result.total, result.succeeded, result.failed, result.skipped) == (2, 2, (), 0)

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

        assert (result.total, result.succeeded, result.failed, result.skipped) == (1, 1, (), 0)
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
        assert result.outcomes[0].reason == "save failed: simulated disk failure"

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
        with pytest.raises(ValueError, match="alpha_policy"):
            analyzer.batch_process(missing, output_dir, alpha_policy="magic")
        with pytest.raises(ValueError, match="background is required"):
            analyzer.batch_process(missing, output_dir, alpha_policy="composite")
        with pytest.raises(ValueError, match="background is not allowed"):
            analyzer.batch_process(missing, output_dir, background="#ffffff")
        assert not output_dir.exists()

    def test_empty_directory_returns_empty_result(self, analyzer, tmp_path):
        input_dir = tmp_path / "empty"
        input_dir.mkdir()
        result = analyzer.batch_process(input_dir, tmp_path / "output")
        assert (result.total, result.succeeded, result.failed, result.skipped) == (0, 0, (), 0)
        manifest = _validated_manifest(result.manifest_path)
        assert manifest["summary"] == {"total": 0, "succeeded": 0, "failed": 0, "skipped": 0}
        assert manifest["inputs"] == []
        assert manifest["outcomes"] == []


class TestBatchOutcomeContract:
    def test_manifest_records_options_and_deterministic_successes(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        nested = input_dir / "nested"
        nested.mkdir(parents=True)
        Image.new("RGB", (5, 5), color=(255, 0, 0)).save(input_dir / "a.png")
        Image.new("RGB", (5, 5), color=(0, 255, 0)).save(nested / "b.png")
        (input_dir / "notes.txt").write_text("not an image", encoding="utf-8")
        output_dir = tmp_path / "output"

        result = analyzer.batch_process(
            input_dir,
            output_dir,
            sort_by="hue",
            max_colors=8,
            output_format="json",
            extractor="legacy",
            harmony_engine="hsv_legacy",
            cmyk_method="device_naive",
        )

        assert result.manifest_path == output_dir / "batch-manifest.json"
        manifest = _validated_manifest(result.manifest_path)
        assert manifest["schema_version"] == "1.0"
        assert manifest["software_version"] == __version__
        assert manifest["limitations"] == list(ANALYSIS_LIMITATIONS)
        assert manifest["assumptions"] == list(ANALYSIS_ASSUMPTIONS)
        assert manifest["input_directory"] == str(input_dir)
        assert manifest["output_directory"] == str(output_dir)
        assert manifest["options"] == {
            "sort_by": "hue",
            "max_colors": 8,
            "output_format": "json",
            "extractor": "legacy",
            "harmony_engine": "hsv_legacy",
            "cmyk_profile": None,
            "cmyk_method": "device_naive",
            "input_profile": None,
            "fail_fast": False,
            "alpha_policy": "visible",
            "background": None,
            "max_pixels": None,
            "max_memory_mb": None,
            "time_budget_seconds": None,
            "allow_large_images": False,
        }
        assert manifest["summary"] == {"total": 2, "succeeded": 2, "failed": 0, "skipped": 0}
        assert manifest["inputs"] == ["a.png", "nested/b.png"]
        assert manifest["outcomes"] == [
            {
                "input": "a.png",
                "status": "succeeded",
                "reason": None,
                "outputs": [
                    {
                        "output": "a.png_analysis.json",
                        "sha256": sha256_bytes((output_dir / "a.png_analysis.json").read_bytes()),
                    }
                ],
            },
            {
                "input": "nested/b.png",
                "status": "succeeded",
                "reason": None,
                "outputs": [
                    {
                        "output": "nested/b.png_analysis.json",
                        "sha256": sha256_bytes(
                            (output_dir / "nested/b.png_analysis.json").read_bytes()
                        ),
                    }
                ],
            },
        ]
        analyzer.batch_process(
            input_dir,
            output_dir,
            sort_by="hue",
            max_colors=8,
            output_format="json",
            extractor="legacy",
            harmony_engine="hsv_legacy",
            cmyk_method="device_naive",
        )
        assert result.manifest_path.read_bytes() == json.dumps(manifest, indent=2).encode()

    def test_css_manifest_records_all_output_checksums(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (5, 5), color=(255, 0, 0)).save(input_dir / "a.png")
        output_dir = tmp_path / "output"

        result = analyzer.batch_process(input_dir, output_dir, output_format="css")

        assert len(result.outcomes[0].outputs) == 3
        manifest = _validated_manifest(result.manifest_path)
        outputs = manifest["outcomes"][0]["outputs"]
        assert [entry["output"] for entry in outputs] == [
            "a.png_tokens.css",
            "a.png_tokens.json",
            "a.png_tailwind.css",
        ]
        for entry in outputs:
            assert entry["sha256"] == sha256_bytes((output_dir / entry["output"]).read_bytes())
        assert result.outcomes[0].reason is None

    def test_fail_fast_marks_remaining_inputs_skipped(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        (input_dir / "a.png").write_bytes(b"not actually an image")
        Image.new("RGB", (5, 5), color=(0, 255, 0)).save(input_dir / "b.png")
        Image.new("RGB", (5, 5), color=(0, 0, 255)).save(input_dir / "c.png")
        output_dir = tmp_path / "output"

        result = analyzer.batch_process(input_dir, output_dir, fail_fast=True)

        assert result.total == 3
        assert result.succeeded == 0
        assert result.failed == (input_dir / "a.png",)
        assert result.skipped == 2
        assert [outcome.status for outcome in result.outcomes] == [
            "failed",
            "skipped",
            "skipped",
        ]
        assert result.outcomes[0].reason.startswith("analysis failed:")
        assert all(outcome.outputs == () for outcome in result.outcomes)
        assert all(
            outcome.reason == "not attempted after fail-fast" for outcome in result.outcomes[1:]
        )
        assert not (output_dir / "b.png_analysis.txt").exists()
        assert not (output_dir / "c.png_analysis.txt").exists()
        manifest = _validated_manifest(result.manifest_path)
        assert manifest["summary"] == {"total": 3, "succeeded": 0, "failed": 1, "skipped": 2}
        assert manifest["options"]["fail_fast"] is True

    def test_interrupt_writes_manifest_and_reraises(self, analyzer, tmp_path, monkeypatch):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        for name in ("a.png", "b.png"):
            Image.new("RGB", (5, 5), color=(255, 0, 0)).save(input_dir / name)
        original_analyze = ImageAnalyzer.analyze_image

        def interrupt(self, file_path, **kwargs):
            if file_path.name == "b.png":
                raise KeyboardInterrupt
            return original_analyze(self, file_path, **kwargs)

        monkeypatch.setattr(ImageAnalyzer, "analyze_image", interrupt)
        output_dir = tmp_path / "output"

        with pytest.raises(KeyboardInterrupt):
            analyzer.batch_process(input_dir, output_dir)

        manifest = _validated_manifest(output_dir / "batch-manifest.json")
        assert manifest["summary"] == {"total": 2, "succeeded": 1, "failed": 0, "skipped": 1}
        assert manifest["outcomes"] == [
            {
                "input": "a.png",
                "status": "succeeded",
                "reason": None,
                "outputs": [
                    {
                        "output": "a.png_analysis.txt",
                        "sha256": sha256_bytes((output_dir / "a.png_analysis.txt").read_bytes()),
                    }
                ],
            },
            {
                "input": "b.png",
                "status": "skipped",
                "reason": "batch interrupted before completion",
                "outputs": [],
            },
        ]

    def test_manifest_without_disclosure_lists_remains_valid(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (5, 5), color=(255, 0, 0)).save(input_dir / "a.png")
        result = analyzer.batch_process(input_dir, tmp_path / "output")
        data = json.loads(result.manifest_path.read_text(encoding="utf-8"))
        for field in ("limitations", "assumptions"):
            assert field in data
            del data[field]
        schema = json.loads(
            resources.files("color_analysis_tool")
            .joinpath("schemas/batch-manifest-v1.json")
            .read_text(encoding="utf-8")
        )
        jsonschema.validate(data, schema)
        assert data["schema_version"] == "1.0"

    def test_manifest_options_without_alpha_fields_remain_valid(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (5, 5), color=(255, 0, 0)).save(input_dir / "a.png")
        result = analyzer.batch_process(input_dir, tmp_path / "output")
        data = json.loads(result.manifest_path.read_text(encoding="utf-8"))
        for field in ("alpha_policy", "background"):
            assert field in data["options"]
            del data["options"][field]
        for field in ("max_pixels", "max_memory_mb", "time_budget_seconds", "allow_large_images"):
            assert field in data["options"]
            del data["options"][field]
        schema = json.loads(
            resources.files("color_analysis_tool")
            .joinpath("schemas/batch-manifest-v1.json")
            .read_text(encoding="utf-8")
        )
        jsonschema.validate(data, schema)
        assert data["schema_version"] == "1.0"

    def test_composite_batch_manifest_and_outputs(self, analyzer, tmp_path):
        # Semi-transparent blue over white composites to #7f7fff in outputs.
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGBA", (5, 5), color=(0, 0, 255, 128)).save(input_dir / "logo.png")
        output_dir = tmp_path / "output"

        result = analyzer.batch_process(
            input_dir,
            output_dir,
            output_format="json",
            alpha_policy="composite",
            background="FFF",
        )

        manifest = _validated_manifest(result.manifest_path)
        options = manifest["options"]
        assert options["alpha_policy"] == "composite"
        assert options["background"] == "#ffffff"
        assert manifest["limitations"] == list(ANALYSIS_LIMITATIONS)
        assert manifest["assumptions"] == list(analysis_assumptions("composite", "#ffffff"))
        assert (
            "Fully transparent pixels are excluded. Pixels with any nonzero alpha are "
            "composited over the declared background #ffffff before palette weighting "
            "and contrast."
        ) in manifest["assumptions"]
        data = json.loads((output_dir / "logo.png_analysis.json").read_text())
        config = data["run_configuration"]
        assert config["alpha_policy"] == "composite"
        assert config["background"] == "#ffffff"
        assert data["dominant_color"] == [127, 127, 255]
        assert data["colors"][0]["hex"] == "#7f7fff"
        assert data["assumptions"] == list(analysis_assumptions("composite", "#ffffff"))
        schema = json.loads(
            resources.files("color_analysis_tool")
            .joinpath("schemas/analysis-v2.json")
            .read_text(encoding="utf-8")
        )
        jsonschema.validate(data, schema)

    def test_no_analysis_result_has_a_failure_reason(self, analyzer, tmp_path, monkeypatch):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (5, 5), color=(255, 0, 0)).save(input_dir / "a.png")
        monkeypatch.setattr(ImageAnalyzer, "analyze_image", lambda *args, **kwargs: None)

        result = analyzer.batch_process(input_dir, tmp_path / "output")

        assert result.succeeded == 0
        assert result.failed == (input_dir / "a.png",)
        assert result.outcomes[0].reason == "analysis failed: no result returned"

    def test_invalid_explicit_profile_aborts_without_manifest(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (5, 5), color=(255, 0, 0)).save(input_dir / "a.png")
        profile = tmp_path / "invalid.icc"
        profile.write_bytes(b"invalid profile")
        output_dir = tmp_path / "output"

        with pytest.raises(OSError, match="cannot open profile"):
            analyzer.batch_process(input_dir, output_dir, input_profile=profile)

        assert not (output_dir / "batch-manifest.json").exists()


class TestBatchResourceGuardrails:
    def test_warning_band_image_fails_while_other_files_process(
        self, analyzer, tmp_path, monkeypatch, caplog
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (4, 3), color=(255, 0, 0)).save(input_dir / "big.png")
        Image.new("RGB", (2, 2), color=(0, 255, 0)).save(input_dir / "small.png")
        output_dir = tmp_path / "output"

        with caplog.at_level(logging.ERROR):
            result = analyzer.batch_process(input_dir, output_dir)

        expected = (
            "analysis failed: Image has 12 pixels, exceeding the effective limit of 10 pixels "
            "(Pillow's default pixel limit). Downscale the image, or pass --allow-large-images "
            "to accept images in Pillow's warning band up to 20 pixels (twice the default limit)."
        )
        assert (result.total, result.succeeded, result.failed, result.skipped) == (
            2,
            1,
            (input_dir / "big.png",),
            0,
        )
        assert result.outcomes[0].status == "failed"
        assert result.outcomes[0].reason == expected
        assert result.outcomes[1].status == "succeeded"
        assert expected in caplog.text
        assert "DOS attack" not in caplog.text
        assert Image.MAX_IMAGE_PIXELS == 10
        manifest = _validated_manifest(result.manifest_path)
        assert manifest["outcomes"][0]["status"] == "failed"
        assert manifest["outcomes"][0]["reason"] == expected

    def test_allow_large_images_accepts_warning_band_while_other_files_process(
        self, analyzer, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (4, 3), color=(255, 0, 0)).save(input_dir / "big.png")
        Image.new("RGB", (2, 2), color=(0, 255, 0)).save(input_dir / "small.png")
        output_dir = tmp_path / "output"

        result = analyzer.batch_process(
            input_dir, output_dir, output_format="json", allow_large_images=True
        )

        assert (result.total, result.succeeded, result.failed, result.skipped) == (2, 2, (), 0)
        manifest = _validated_manifest(result.manifest_path)
        assert manifest["options"]["allow_large_images"] is True
        data = json.loads((output_dir / "big.png_analysis.json").read_text())
        assert data["run_configuration"]["allow_large_images"] is True
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_allow_large_images_accepts_warning_band_tiff(
        self, analyzer, tmp_path, monkeypatch, caplog
    ):
        # TIFF rechecks Pillow's global pixel limit during decode; the batch
        # opt-in must accept it without a failed outcome or raw wording
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (4, 3), color=(255, 0, 0)).save(input_dir / "big.tiff")
        Image.new("RGB", (2, 2), color=(0, 255, 0)).save(input_dir / "small.png")
        output_dir = tmp_path / "output"

        with caplog.at_level(logging.ERROR):
            result = analyzer.batch_process(
                input_dir, output_dir, output_format="json", allow_large_images=True
            )

        assert (result.total, result.succeeded, result.failed, result.skipped) == (2, 2, (), 0)
        assert "DOS attack" not in caplog.text
        manifest = _validated_manifest(result.manifest_path)
        assert manifest["options"]["allow_large_images"] is True
        assert all(outcome["status"] == "succeeded" for outcome in manifest["outcomes"])
        output_text = (output_dir / "big.tiff_analysis.json").read_text()
        assert json.loads(output_text)["run_configuration"]["allow_large_images"] is True
        assert "DOS attack" not in output_text
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_escaping_decompression_bomb_warning_is_translated_in_batch(
        self, analyzer, tmp_path, monkeypatch, caplog
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (4, 3), color=(255, 0, 0)).save(input_dir / "a.png")
        Image.new("RGB", (2, 2), color=(0, 255, 0)).save(input_dir / "b.png")
        output_dir = tmp_path / "output"
        real_analyze = analyzer.analyze_image
        raw_message = (
            "Image size (12 pixels) exceeds limit of 10 pixels, "
            "could be decompression bomb DOS attack."
        )

        def mixed_analyze(file_path, **kwargs):
            if file_path.name == "a.png":
                raise Image.DecompressionBombWarning(raw_message)
            return real_analyze(file_path, **kwargs)

        monkeypatch.setattr(analyzer, "analyze_image", mixed_analyze)
        expected = (
            "analysis failed: Image has 12 pixels, exceeding the effective limit of 10 pixels "
            "(Pillow's default pixel limit). Downscale the image, or pass --allow-large-images "
            "to accept images in Pillow's warning band up to 20 pixels (twice the default limit)."
        )
        with caplog.at_level(logging.ERROR):
            result = analyzer.batch_process(input_dir, output_dir)

        assert (result.total, result.succeeded, result.failed, result.skipped) == (
            2,
            1,
            (input_dir / "a.png",),
            0,
        )
        assert result.outcomes[0].reason == expected
        assert result.outcomes[1].status == "succeeded"
        assert "DOS attack" not in caplog.text
        manifest = _validated_manifest(result.manifest_path)
        assert manifest["outcomes"][0]["reason"] == expected
        assert "DOS attack" not in result.manifest_path.read_text()
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_allow_large_images_with_tighter_pixel_budget_rejects_warning_band(
        self, analyzer, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (4, 3), color=(255, 0, 0)).save(input_dir / "big.png")
        output_dir = tmp_path / "output"

        result = analyzer.batch_process(
            input_dir, output_dir, allow_large_images=True, max_pixels=11
        )

        assert result.total == 1
        assert result.succeeded == 0
        assert result.failed == (input_dir / "big.png",)
        assert result.outcomes[0].reason == (
            "analysis failed: Image has 12 pixels, exceeding the effective limit of 11 pixels "
            "(--max-pixels). Downscale the image or raise the --max-pixels budget."
        )
        manifest = _validated_manifest(result.manifest_path)
        assert manifest["options"]["allow_large_images"] is True
        assert manifest["options"]["max_pixels"] == 11
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_time_budget_failures_do_not_abort_batch(self, analyzer, tmp_path, monkeypatch):
        ticks = iter([0.0, 10.0, 0.0, 10.0])
        monkeypatch.setattr("color_analysis_tool.analyzer.time.monotonic", lambda: next(ticks))
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        for name in ("a.png", "b.png"):
            Image.new("RGB", (5, 5), color=(255, 0, 0)).save(input_dir / name)
        output_dir = tmp_path / "output"

        result = analyzer.batch_process(input_dir, output_dir, time_budget_seconds=1)

        assert result.total == 2
        assert result.succeeded == 0
        assert result.failed == (input_dir / "a.png", input_dir / "b.png")
        assert result.skipped == 0
        assert all(
            outcome.status == "failed" and "exceeded the time budget" in outcome.reason
            for outcome in result.outcomes
        )
        manifest = _validated_manifest(result.manifest_path)
        assert manifest["summary"] == {"total": 2, "succeeded": 0, "failed": 2, "skipped": 0}
        assert manifest["options"]["time_budget_seconds"] == 1
        assert manifest["options"]["allow_large_images"] is False

    def test_pixel_budget_rejects_large_file_and_records_options(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (5, 5), color=(255, 0, 0)).save(input_dir / "big.png")
        Image.new("RGB", (2, 2), color=(0, 255, 0)).save(input_dir / "small.png")
        output_dir = tmp_path / "output"

        result = analyzer.batch_process(
            input_dir,
            output_dir,
            max_pixels=10,
            max_memory_mb=1,
            time_budget_seconds=60,
        )

        assert result.total == 2
        assert result.succeeded == 1
        assert result.failed == (input_dir / "big.png",)
        manifest = _validated_manifest(result.manifest_path)
        assert manifest["options"]["max_pixels"] == 10
        assert manifest["options"]["max_memory_mb"] == 1
        assert manifest["options"]["time_budget_seconds"] == 60
        assert manifest["options"]["allow_large_images"] is False
        assert manifest["outcomes"][0]["status"] == "failed"
        assert result.outcomes[0].reason == (
            "analysis failed: Image has 25 pixels, exceeding the effective limit of 10 pixels "
            "(--max-pixels). Downscale the image or raise the --max-pixels budget."
        )

    def test_webp_pre_open_budget_failure_is_recorded_in_batch(self, analyzer, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        huge = input_dir / "huge.webp"
        huge.write_bytes(_webp_vp8x_header(4000, 4000))
        Image.new("RGB", (2, 2), color=(0, 255, 0)).save(input_dir / "small.png")
        output_dir = tmp_path / "output"

        result = analyzer.batch_process(input_dir, output_dir, max_memory_mb=1)

        expected = (
            "analysis failed: Image has 16000000 pixels, exceeding the effective limit of "
            "262144 pixels (--max-memory-mb 1 MB (derived 262144 pixels at 4 bytes per "
            "pixel)). Downscale the image or raise the --max-memory-mb budget."
        )
        assert (result.total, result.succeeded, result.failed, result.skipped) == (
            2,
            1,
            (huge,),
            0,
        )
        assert result.outcomes[0].reason == expected
        manifest = _validated_manifest(result.manifest_path)
        assert manifest["options"]["max_memory_mb"] == 1
        assert manifest["outcomes"][0]["reason"] == expected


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

        assert (result.total, result.succeeded, result.failed, result.skipped) == (1, 1, (), 0)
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

        assert (result.total, result.succeeded, result.failed, result.skipped) == (1, 1, (), 0)
        assert (output_dir / "nested" / "img.png_analysis.txt").exists()
