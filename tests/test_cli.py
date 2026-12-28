"""Tests for the command-line interface (cli.py).

CLI tests invoke main() with monkeypatched sys.argv and assert on
SystemExit codes and produced files, covering argument parsing, output
format selection, batch mode, and error paths. Fresh-process tests run
python -m color_analysis_tool.cli to verify the module entry point,
published JSON schema, determinism, and process exit codes.
"""

import json
import logging
import os
import subprocess
import sys
from importlib import resources

import jsonschema
import pytest
from PIL import Image

from color_analysis_tool import cli
from color_analysis_tool.analyzer import ImageAnalyzer
from color_analysis_tool.cli import main
from color_analysis_tool.provenance import (
    ANALYSIS_ASSUMPTIONS,
    analysis_assumptions,
)
from color_analysis_tool.verification import SourceVerification

from .helpers import (
    bundled_profile_digest,
    bundled_profile_path,
    sha256_bytes,
    srgb_profile_bytes,
)


@pytest.fixture
def red_image(tmp_path):
    """A 5x5 solid red PNG."""
    img = Image.new("RGB", (5, 5), color=(255, 0, 0))
    path = tmp_path / "red.png"
    img.save(path)
    return path


@pytest.fixture
def image_dir(tmp_path):
    """A directory with two images and one non-image file."""
    input_dir = tmp_path / "input"
    input_dir.mkdir()
    Image.new("RGB", (5, 5), color=(255, 0, 0)).save(input_dir / "a.png")
    Image.new("RGB", (5, 5), color=(0, 255, 0)).save(input_dir / "b.png")
    (input_dir / "notes.txt").write_text("not an image")
    return input_dir


@pytest.fixture
def semi_blue_image(tmp_path):
    """A 5x5 RGBA image of blue at alpha 128."""
    img = Image.new("RGBA", (5, 5), color=(0, 0, 255, 128))
    path = tmp_path / "logo.png"
    img.save(path)
    return path


def run_cli(monkeypatch, *args):
    """Invoke main() with the given command-line arguments."""
    monkeypatch.setattr("sys.argv", ["color-analysis", *(str(a) for a in args)])
    main()


def run_cli_subprocess(cwd, *args, env=None):
    """Run the CLI in a fresh interpreter and capture its output."""
    return subprocess.run(
        [sys.executable, "-m", "color_analysis_tool.cli", *(str(a) for a in args)],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


# --- basic invocation ------------------------------------------------------


class TestBasicInvocation:
    def test_version_flag(self, monkeypatch, capsys):
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, "--version")
        assert exc_info.value.code == 0
        assert "color-analysis" in capsys.readouterr().out

    def test_single_file_txt(self, monkeypatch, red_image, tmp_path):
        out = tmp_path / "out"
        run_cli(monkeypatch, red_image, out)
        assert (out / "red.png_analysis.txt").exists()

    def test_single_file_json(self, monkeypatch, red_image, tmp_path):
        out = tmp_path / "out"
        run_cli(monkeypatch, red_image, out, "-f", "json")
        data = json.loads((out / "red.png_analysis.json").read_text())
        assert data["dominant_color"] == [255, 0, 0]

    def test_single_file_css(self, monkeypatch, red_image, tmp_path):
        out = tmp_path / "out"
        run_cli(monkeypatch, red_image, out, "-f", "css")
        assert (out / "red.png_tokens.css").exists()
        assert (out / "red.png_tokens.json").exists()
        assert (out / "red.png_tailwind.css").exists()

    def test_sort_option_recorded(self, monkeypatch, red_image, tmp_path):
        out = tmp_path / "out"
        run_cli(monkeypatch, red_image, out, "-s", "hue")
        content = (out / "red.png_analysis.txt").read_text()
        assert "sorted by hue" in content

    def test_colors_flag(self, monkeypatch, tmp_path):
        img = Image.new("RGB", (10, 10), color=(255, 0, 0))
        for y in range(5, 10):
            for x in range(10):
                img.putpixel((x, y), (0, 0, 255))
        path = tmp_path / "two.png"
        img.save(path)
        out = tmp_path / "out"
        run_cli(monkeypatch, path, out, "-c", "2", "-f", "json")
        data = json.loads((out / "two.png_analysis.json").read_text())
        assert len(data["colors"]) <= 2

    def test_colors_auto_accepted(self, monkeypatch, red_image, tmp_path):
        out = tmp_path / "out"
        run_cli(monkeypatch, red_image, out, "-c", "auto")
        assert (out / "red.png_analysis.txt").exists()

    def test_colors_invalid_string_rejected(self, monkeypatch, red_image, tmp_path):
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, red_image, tmp_path / "out", "-c", "many")
        assert exc_info.value.code == 2  # argparse parser.error

    def test_default_is_auto_and_bounded(self, monkeypatch, tmp_path):
        # No -c flag on a 1024-color image: auto must bound the palette
        img = Image.new("RGB", (32, 32))
        for i in range(1024):
            img.putpixel((i % 32, i // 32), (i % 256, i // 256, (i * 7) % 256))
        path = tmp_path / "colorful.png"
        img.save(path)
        out = tmp_path / "out"
        run_cli(monkeypatch, path, out, "-f", "json")
        data = json.loads((out / "colorful.png_analysis.json").read_text())
        assert len(data["colors"]) <= 32

    def test_verbose_flag(self, monkeypatch, red_image, tmp_path):
        out = tmp_path / "out"
        run_cli(monkeypatch, red_image, out, "-v")
        assert (out / "red.png_analysis.txt").exists()


# --- batch mode ------------------------------------------------------------


class TestBatchMode:
    def test_directory_batch(self, monkeypatch, image_dir, tmp_path):
        out = tmp_path / "out"
        run_cli(monkeypatch, image_dir, out)
        assert (out / "a.png_analysis.txt").exists()
        assert (out / "b.png_analysis.txt").exists()
        assert (out / "batch-manifest.json").exists()

    def test_non_image_files_are_skipped(self, monkeypatch, image_dir, tmp_path):
        out = tmp_path / "out"
        run_cli(monkeypatch, image_dir, out)
        assert not (out / "notes.txt_analysis.txt").exists()

    def test_batch_json(self, monkeypatch, image_dir, tmp_path):
        out = tmp_path / "out"
        run_cli(monkeypatch, image_dir, out, "-f", "json")
        assert (out / "a.png_analysis.json").exists()
        assert (out / "b.png_analysis.json").exists()

    def test_batch_with_failed_image_exits_1(self, monkeypatch, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (5, 5), color=(255, 0, 0)).save(input_dir / "ok.png")
        (input_dir / "corrupt.png").write_bytes(b"not actually an image")
        out = tmp_path / "out"
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, input_dir, out)
        assert exc_info.value.code == 1
        assert (out / "ok.png_analysis.txt").exists()
        assert not (out / "corrupt.png_analysis.txt").exists()

    def test_fail_fast_stops_after_first_failure(self, monkeypatch, tmp_path, caplog):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        (input_dir / "a.png").write_bytes(b"not actually an image")
        for name in ("b.png", "c.png"):
            Image.new("RGB", (5, 5), color=(0, 255, 0)).save(input_dir / name)
        out = tmp_path / "out"

        with caplog.at_level(logging.ERROR):
            with pytest.raises(SystemExit) as exc_info:
                run_cli(monkeypatch, input_dir, out, "--fail-fast")

        assert exc_info.value.code == 1
        assert "2 skipped" in caplog.text
        assert not (out / "b.png_analysis.txt").exists()
        assert not (out / "c.png_analysis.txt").exists()
        manifest = json.loads((out / "batch-manifest.json").read_text(encoding="utf-8"))
        assert manifest["summary"] == {"total": 3, "succeeded": 0, "failed": 1, "skipped": 2}
        assert manifest["options"]["fail_fast"] is True

    def test_batch_interrupt_writes_manifest_and_exits_130(self, monkeypatch, image_dir, tmp_path):
        def interrupt(*args, **kwargs):
            raise KeyboardInterrupt

        monkeypatch.setattr(ImageAnalyzer, "analyze_image", interrupt)
        out = tmp_path / "out"
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, image_dir, out)

        assert exc_info.value.code == 130
        manifest = json.loads((out / "batch-manifest.json").read_text(encoding="utf-8"))
        assert manifest["summary"] == {"total": 2, "succeeded": 0, "failed": 0, "skipped": 2}

    def test_batch_interrupt_manifest_failure_exits_130(
        self, monkeypatch, image_dir, tmp_path, caplog
    ):
        def interrupt(*args, **kwargs):
            raise KeyboardInterrupt

        def fail_manifest(*args, **kwargs):
            raise OSError("simulated manifest failure")

        monkeypatch.setattr(ImageAnalyzer, "analyze_image", interrupt)
        monkeypatch.setattr(
            "color_analysis_tool.io.manifest.write_batch_manifest",
            fail_manifest,
        )
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, image_dir, tmp_path / "out")

        assert exc_info.value.code == 130
        assert "Failed to write interrupted batch manifest" in caplog.text
        assert "simulated manifest failure" in caplog.text

    def test_empty_directory_batch_exits_1(self, monkeypatch, tmp_path):
        input_dir = tmp_path / "empty"
        input_dir.mkdir()
        out = tmp_path / "out"
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, input_dir, out)
        assert exc_info.value.code == 1
        manifest = json.loads((out / "batch-manifest.json").read_text(encoding="utf-8"))
        assert manifest["summary"] == {"total": 0, "succeeded": 0, "failed": 0, "skipped": 0}


# --- error paths and exit codes --------------------------------------------


class TestErrorPaths:
    def test_invalid_input_path_exits_1(self, monkeypatch, tmp_path):
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, tmp_path / "missing.png", tmp_path / "out")
        assert exc_info.value.code == 1

    def test_unanalyzable_file_exits_1(self, monkeypatch, tmp_path):
        bad = tmp_path / "broken.png"
        bad.write_bytes(b"this is not an image")
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, bad, tmp_path / "out")
        assert exc_info.value.code == 1

    def test_negative_colors_rejected(self, monkeypatch, red_image, tmp_path):
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, red_image, tmp_path / "out", "-c", "-1")
        assert exc_info.value.code == 2  # argparse parser.error

    def test_invalid_format_rejected(self, monkeypatch, red_image, tmp_path):
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, red_image, tmp_path / "out", "-f", "xml")
        assert exc_info.value.code == 2  # argparse choices validation

    def test_colors_above_256_rejected(self, monkeypatch, red_image, tmp_path):
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, red_image, tmp_path / "out", "-c", "300")
        assert exc_info.value.code == 2  # argparse parser.error

    def test_keyboard_interrupt_exits_130(self, monkeypatch, red_image, tmp_path):
        def raise_interrupt(*args, **kwargs):
            raise KeyboardInterrupt

        monkeypatch.setattr(ImageAnalyzer, "analyze_image", raise_interrupt)
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, red_image, tmp_path / "out")
        assert exc_info.value.code == 130

    def test_unexpected_exception_exits_1(self, monkeypatch, red_image, tmp_path):
        def raise_error(*args, **kwargs):
            raise RuntimeError("boom")

        monkeypatch.setattr(ImageAnalyzer, "analyze_image", raise_error)
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, red_image, tmp_path / "out")
        assert exc_info.value.code == 1

    def test_unexpected_exception_verbose_logs_traceback(
        self, monkeypatch, red_image, tmp_path, caplog
    ):
        def raise_error(*args, **kwargs):
            raise RuntimeError("boom")

        monkeypatch.setattr(ImageAnalyzer, "analyze_image", raise_error)
        with caplog.at_level(logging.ERROR):
            with pytest.raises(SystemExit) as exc_info:
                run_cli(monkeypatch, red_image, tmp_path / "out", "-v")
        assert exc_info.value.code == 1
        assert any(record.exc_info for record in caplog.records)

    def test_nonexistent_input_exits_1(self, monkeypatch, tmp_path):
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, tmp_path / "does-not-exist.png", tmp_path / "out")
        assert exc_info.value.code == 1

    def test_output_path_existing_file_exits_1(self, monkeypatch, red_image, tmp_path):
        occupied = tmp_path / "output.txt"
        occupied.write_text("not a directory")
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, red_image, occupied)
        assert exc_info.value.code == 1
        assert occupied.read_text() == "not a directory"

    def test_get_version_fallback(self, monkeypatch):
        import color_analysis_tool
        from color_analysis_tool.cli import _get_version

        monkeypatch.delattr(color_analysis_tool, "__version__")
        assert _get_version() == "unknown"

    def test_module_invocation(self, monkeypatch, capsys):
        # Running the module as __main__ exercises the __main__ guard;
        # drop the cached module first so runpy executes it fresh
        import runpy
        import sys

        monkeypatch.delitem(sys.modules, "color_analysis_tool.cli", raising=False)
        monkeypatch.setattr("sys.argv", ["color-analysis", "--version"])
        with pytest.raises(SystemExit) as exc_info:
            runpy.run_module("color_analysis_tool.cli", run_name="__main__")
        assert exc_info.value.code == 0
        assert "color-analysis" in capsys.readouterr().out

    def test_deterministic_json_on_high_color_image(self, monkeypatch, tmp_path):
        # 1024 unique colors exercise the clustering path through the CLI;
        # two runs must produce byte-identical JSON (reproducibility claim)
        img = Image.new("RGB", (32, 32))
        for i in range(1024):
            img.putpixel((i % 32, i // 32), (i % 256, i // 256, (i * 7) % 256))
        path = tmp_path / "high_color.png"
        img.save(path)

        out_a, out_b = tmp_path / "out_a", tmp_path / "out_b"
        run_cli(monkeypatch, path, out_a, "-f", "json")
        run_cli(monkeypatch, path, out_b, "-f", "json")
        assert (out_a / "high_color.png_analysis.json").read_bytes() == (
            out_b / "high_color.png_analysis.json"
        ).read_bytes()


# --- fresh-process integration -----------------------------------------------


class TestSubprocessIntegration:
    """Exercise the real module entry point in fresh interpreters."""

    @staticmethod
    def _schema():
        schema_path = (
            resources.files("color_analysis_tool").joinpath("schemas").joinpath("analysis-v2.json")
        )
        return json.loads(schema_path.read_text(encoding="utf-8"))

    def test_single_file_json_matches_schema_across_processes(self, tmp_path):
        img = Image.new("RGB", (16, 16))
        for i in range(256):
            img.putpixel((i % 16, i // 16), (i % 256, i // 16, (i * 7) % 256))
        source = tmp_path / "colorful.png"
        img.save(source)

        outputs = []
        for seed in ("1", "2"):
            out = tmp_path / f"out-{seed}"
            env = dict(os.environ, PYTHONHASHSEED=seed)
            result = run_cli_subprocess(tmp_path, source, out, "-f", "json", "-c", "8", env=env)
            assert result.returncode == 0, result.stderr
            assert "Traceback" not in result.stderr
            outputs.append((out / "colorful.png_analysis.json").read_bytes())

        # Deterministic output must not depend on the interpreter hash seed
        assert outputs[0] == outputs[1]
        data = json.loads(outputs[0])
        assert data["schema_version"] == "2.0"
        jsonschema.validate(data, self._schema())

    def test_failing_batch_exits_1(self, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (5, 5), color=(255, 0, 0)).save(input_dir / "ok.png")
        (input_dir / "corrupt.png").write_bytes(b"not actually an image")
        out = tmp_path / "out"

        result = run_cli_subprocess(tmp_path, input_dir, out)

        assert result.returncode == 1
        assert (out / "ok.png_analysis.txt").exists()
        assert not (out / "corrupt.png_analysis.txt").exists()
        assert "Traceback" not in result.stderr

    def test_verify_sources_exits_0(self, tmp_path):
        result = run_cli_subprocess(tmp_path, "--verify-sources")

        assert result.returncode == 0, result.stderr
        assert "All reference checks passed." in result.stdout


# --- v2 engine flags ----------------------------------------------------------


class TestEngineFlags:
    def test_legacy_extractor_flag(self, monkeypatch, red_image, tmp_path):
        out = tmp_path / "out"
        run_cli(monkeypatch, red_image, out, "--extractor", "legacy")
        assert (out / "red.png_analysis.txt").exists()

    def test_invalid_extractor_rejected(self, monkeypatch, red_image, tmp_path):
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, red_image, tmp_path / "out", "--extractor", "magic")
        assert exc_info.value.code == 2  # argparse choices validation

    def test_harmony_engine_flag(self, monkeypatch, red_image, tmp_path):
        out = tmp_path / "out"
        run_cli(monkeypatch, red_image, out, "-f", "json", "--harmony-engine", "hsv_legacy")
        data = json.loads((out / "red.png_analysis.json").read_text())
        assert data["schema_version"] == "2.0"
        assert data["colors"][0]["harmonies"]["complementary"] == [[0, 255, 255]]

    def test_harmony_engine_flag_labels_txt(self, monkeypatch, red_image, tmp_path):
        out = tmp_path / "out"
        run_cli(monkeypatch, red_image, out, "--harmony-engine", "hsv_legacy")
        content = (out / "red.png_analysis.txt").read_text()
        assert "Harmony Candidates (v1 HSV hue rotation):" in content

    def test_invalid_harmony_engine_rejected(self, monkeypatch, red_image, tmp_path):
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, red_image, tmp_path / "out", "--harmony-engine", "magic")
        assert exc_info.value.code == 2

    def test_default_harmonies_are_oklch(self, monkeypatch, red_image, tmp_path):
        out = tmp_path / "out"
        run_cli(monkeypatch, red_image, out, "-f", "json")
        data = json.loads((out / "red.png_analysis.json").read_text())
        # The OkLCh complement of red is not the HSV cyan
        assert data["colors"][0]["harmonies"]["complementary"] != [[0, 255, 255]]

    def test_input_profile_flag(self, monkeypatch, red_image, tmp_path):
        profile = tmp_path / "working-srgb.icc"
        profile_bytes = srgb_profile_bytes()
        profile.write_bytes(profile_bytes)
        out = tmp_path / "out"
        run_cli(
            monkeypatch,
            red_image,
            out,
            "-f",
            "json",
            "--input-profile",
            profile,
        )
        data = json.loads((out / "red.png_analysis.json").read_text())
        assert data["input_profile"] == {
            "display_name": "working-srgb.icc",
            "source": "explicit",
            "sha256": sha256_bytes(profile_bytes),
        }

    def test_cmyk_profile_flag(self, monkeypatch, red_image, tmp_path):
        out = tmp_path / "out"
        run_cli(
            monkeypatch,
            red_image,
            out,
            "-f",
            "json",
            "--cmyk-profile",
            bundled_profile_path(),
        )
        data = json.loads((out / "red.png_analysis.json").read_text())
        assert data["cmyk_profile"] == {
            "display_name": "ISOcoated_v2_eci.icc",
            "source": "explicit",
            "sha256": bundled_profile_digest(),
        }

    def test_cmyk_method_flag(self, monkeypatch, red_image, tmp_path):
        out = tmp_path / "out"
        run_cli(monkeypatch, red_image, out, "-f", "json", "--cmyk-method", "device_naive")
        data = json.loads((out / "red.png_analysis.json").read_text())
        assert data["colors"][0]["cmyk"] == [0, 100, 100, 0]
        assert data["cmyk_profile"] == {
            "display_name": "device_naive formula, no ICC profile",
            "source": "assumed",
            "sha256": None,
        }
        assert data["run_configuration"]["cmyk_method"] == "device_naive"

    def test_flags_recorded_in_run_configuration(self, monkeypatch, red_image, tmp_path):
        out = tmp_path / "out"
        run_cli(
            monkeypatch,
            red_image,
            out,
            "--extractor",
            "legacy",
            "--harmony-engine",
            "hsv_legacy",
            "--cmyk-method",
            "device_naive",
            "-s",
            "hue",
            "-c",
            "4",
            "-f",
            "json",
        )
        config = json.loads((out / "red.png_analysis.json").read_text())["run_configuration"]
        assert config["extractor"] == "legacy"
        assert config["harmony_engine"] == "hsv_legacy"
        assert config["cmyk_method"] == "device_naive"
        assert config["max_colors"] == 4
        assert config["k"] is None
        assert config["sort_order"] == "hue"
        assert config["truncation"] is None
        assert config["allow_large_images"] is False

    def test_invalid_cmyk_method_rejected(self, monkeypatch, red_image, tmp_path):
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, red_image, tmp_path / "out", "--cmyk-method", "magic")
        assert exc_info.value.code == 2

    def test_batch_with_engine_flags(self, monkeypatch, image_dir, tmp_path):
        out = tmp_path / "out"
        run_cli(
            monkeypatch,
            image_dir,
            out,
            "--extractor",
            "legacy",
            "--harmony-engine",
            "hsv_legacy",
        )
        assert (out / "a.png_analysis.txt").exists()
        assert (out / "b.png_analysis.txt").exists()


# --- alpha policy flags ------------------------------------------------------


class TestAlphaFlags:
    def test_default_visible_policy_recorded(self, monkeypatch, red_image, tmp_path):
        out = tmp_path / "out"
        run_cli(monkeypatch, red_image, out, "-f", "json")
        data = json.loads((out / "red.png_analysis.json").read_text())
        config = data["run_configuration"]
        assert config["alpha_policy"] == "visible"
        assert config["background"] is None
        assert data["assumptions"] == list(ANALYSIS_ASSUMPTIONS)

    def test_composite_flags_recorded_and_output_composited(
        self, monkeypatch, semi_blue_image, tmp_path
    ):
        out = tmp_path / "out"
        run_cli(
            monkeypatch,
            semi_blue_image,
            out,
            "--alpha-policy",
            "composite",
            "--background",
            "FFF",
            "-f",
            "json",
        )
        data = json.loads((out / "logo.png_analysis.json").read_text())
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

    def test_batch_composite_flags_recorded_in_manifest(self, monkeypatch, tmp_path):
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGBA", (5, 5), color=(0, 0, 255, 128)).save(input_dir / "logo.png")
        out = tmp_path / "out"
        run_cli(
            monkeypatch,
            input_dir,
            out,
            "--alpha-policy",
            "composite",
            "--background",
            "#FFFFFF",
            "-f",
            "json",
        )
        manifest = json.loads((out / "batch-manifest.json").read_text(encoding="utf-8"))
        schema = json.loads(
            resources.files("color_analysis_tool")
            .joinpath("schemas/batch-manifest-v1.json")
            .read_text(encoding="utf-8")
        )
        jsonschema.validate(manifest, schema)
        options = manifest["options"]
        assert options["alpha_policy"] == "composite"
        assert options["background"] == "#ffffff"
        assert manifest["assumptions"] == list(analysis_assumptions("composite", "#ffffff"))
        data = json.loads((out / "logo.png_analysis.json").read_text())
        assert data["run_configuration"]["alpha_policy"] == "composite"
        assert data["run_configuration"]["background"] == "#ffffff"
        assert data["dominant_color"] == [127, 127, 255]

    @pytest.mark.parametrize(
        ("args", "message"),
        [
            (("--alpha-policy", "magic"), "invalid choice"),
            (("--alpha-policy", "composite"), "background is required"),
            (("--background", "#ffffff"), "background is not allowed"),
            (("--alpha-policy", "visible", "--background", "fff"), "background is not allowed"),
            (("--alpha-policy", "composite", "--background", "#12zz34"), "background:"),
        ],
    )
    def test_invalid_alpha_options_exit_2(
        self, monkeypatch, red_image, tmp_path, capsys, args, message
    ):
        out = tmp_path / "out"
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, red_image, out, *args)
        assert exc_info.value.code == 2
        assert message in capsys.readouterr().err
        assert not out.exists()


# --- resource budget flags --------------------------------------------------


class TestBudgetFlags:
    def test_flags_recorded_in_run_configuration(self, monkeypatch, red_image, tmp_path):
        out = tmp_path / "out"
        run_cli(
            monkeypatch,
            red_image,
            out,
            "--max-pixels",
            "25",
            "--max-memory-mb",
            "1",
            "--time-budget-seconds",
            "60",
            "-f",
            "json",
        )
        data = json.loads((out / "red.png_analysis.json").read_text())
        config = data["run_configuration"]
        assert config["max_pixels"] == 25
        assert config["max_memory_mb"] == 1
        assert config["time_budget_seconds"] == 60.0
        assert config["analysis_truncation"] is None
        assert config["allow_large_images"] is False
        schema = json.loads(
            resources.files("color_analysis_tool")
            .joinpath("schemas/analysis-v2.json")
            .read_text(encoding="utf-8")
        )
        jsonschema.validate(data, schema)

    def test_pixel_budget_rejection_exits_1(self, monkeypatch, red_image, tmp_path, caplog):
        out = tmp_path / "out"
        with caplog.at_level(logging.ERROR):
            with pytest.raises(SystemExit) as exc_info:
                run_cli(monkeypatch, red_image, out, "--max-pixels", "24")
        assert exc_info.value.code == 1
        assert not out.exists()
        assert (
            "Image has 25 pixels, exceeding the effective limit of 24 pixels (--max-pixels). "
            "Downscale the image or raise the --max-pixels budget."
        ) in caplog.text
        assert "DOS attack" not in caplog.text

    def test_time_budget_failure_exits_1_with_clear_message(
        self, monkeypatch, red_image, tmp_path, caplog
    ):
        ticks = iter([0.0, 10.0])
        monkeypatch.setattr("color_analysis_tool.analyzer.time.monotonic", lambda: next(ticks))
        out = tmp_path / "out"
        with caplog.at_level(logging.ERROR):
            with pytest.raises(SystemExit) as exc_info:
                run_cli(monkeypatch, red_image, out, "--time-budget-seconds", "1")
        assert exc_info.value.code == 1
        assert not out.exists()
        assert "exceeded the time budget of 1 second" in caplog.text
        assert "Failed to analyze image" in caplog.text

    @pytest.mark.parametrize(
        ("args", "message"),
        [
            (("--max-pixels", "0"), "--max-pixels must be a positive integer"),
            (("--max-pixels", "1.5"), "--max-pixels must be a positive integer"),
            (("--max-memory-mb", "0"), "--max-memory-mb must be a positive integer"),
            (("--max-memory-mb", "abc"), "--max-memory-mb must be a positive integer"),
            (
                ("--time-budget-seconds", "0"),
                "--time-budget-seconds must be a positive finite number",
            ),
            (
                ("--time-budget-seconds", "-1"),
                "--time-budget-seconds must be a positive finite number",
            ),
            (
                ("--time-budget-seconds", "nan"),
                "--time-budget-seconds must be a positive finite number",
            ),
            (
                ("--time-budget-seconds", "inf"),
                "--time-budget-seconds must be a positive finite number",
            ),
            (
                ("--time-budget-seconds", "fast"),
                "--time-budget-seconds must be a positive finite number",
            ),
        ],
    )
    def test_invalid_budget_options_exit_2(
        self, monkeypatch, red_image, tmp_path, capsys, args, message
    ):
        out = tmp_path / "out"
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, red_image, out, *args)
        assert exc_info.value.code == 2
        assert message in capsys.readouterr().err
        assert not out.exists()

    def test_batch_budget_flags_recorded_in_manifest(self, monkeypatch, image_dir, tmp_path):
        out = tmp_path / "out"
        run_cli(
            monkeypatch,
            image_dir,
            out,
            "--max-pixels",
            "25",
            "--max-memory-mb",
            "1",
            "--time-budget-seconds",
            "60",
            "-f",
            "json",
        )
        manifest = json.loads((out / "batch-manifest.json").read_text(encoding="utf-8"))
        schema = json.loads(
            resources.files("color_analysis_tool")
            .joinpath("schemas/batch-manifest-v1.json")
            .read_text(encoding="utf-8")
        )
        jsonschema.validate(manifest, schema)
        options = manifest["options"]
        assert options["max_pixels"] == 25
        assert options["max_memory_mb"] == 1
        assert options["time_budget_seconds"] == 60.0
        data = json.loads((out / "a.png_analysis.json").read_text())
        assert data["run_configuration"]["max_pixels"] == 25
        assert data["run_configuration"]["time_budget_seconds"] == 60.0
        assert options["allow_large_images"] is False

    def test_allow_large_images_flag_controls_warning_band_images(
        self, monkeypatch, tmp_path, caplog
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        image_path = tmp_path / "warning.png"
        Image.new("RGB", (4, 3), color=(255, 0, 0)).save(image_path)
        out = tmp_path / "out"
        with caplog.at_level(logging.ERROR):
            with pytest.raises(SystemExit) as exc_info:
                run_cli(monkeypatch, image_path, out)
        assert exc_info.value.code == 1
        assert not out.exists()
        assert (
            "Image has 12 pixels, exceeding the effective limit of 10 pixels "
            "(Pillow's default pixel limit). Downscale the image, or pass "
            "--allow-large-images to accept images in Pillow's warning band "
            "up to 20 pixels (twice the default limit)."
        ) in caplog.text
        assert "DOS attack" not in caplog.text
        caplog.clear()
        run_cli(monkeypatch, image_path, out, "--allow-large-images", "-f", "json")
        assert all(record.levelno < logging.ERROR for record in caplog.records)
        data = json.loads((out / "warning.png_analysis.json").read_text())
        assert data["run_configuration"]["allow_large_images"] is True
        schema = json.loads(
            resources.files("color_analysis_tool")
            .joinpath("schemas/analysis-v2.json")
            .read_text(encoding="utf-8")
        )
        jsonschema.validate(data, schema)
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_batch_allow_large_images_flag_controls_warning_band_images(
        self, monkeypatch, tmp_path
    ):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
        input_dir = tmp_path / "input"
        input_dir.mkdir()
        Image.new("RGB", (4, 3), color=(255, 0, 0)).save(input_dir / "warning.png")
        out = tmp_path / "out"
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, input_dir, out, "-f", "json")
        assert exc_info.value.code == 1
        manifest_schema = json.loads(
            resources.files("color_analysis_tool")
            .joinpath("schemas/batch-manifest-v1.json")
            .read_text(encoding="utf-8")
        )
        manifest = json.loads((out / "batch-manifest.json").read_text(encoding="utf-8"))
        jsonschema.validate(manifest, manifest_schema)
        assert manifest["options"]["allow_large_images"] is False
        outcome = manifest["outcomes"][0]
        assert outcome["status"] == "failed"
        assert outcome["reason"] == (
            "analysis failed: Image has 12 pixels, exceeding the effective limit of 10 pixels "
            "(Pillow's default pixel limit). Downscale the image, or pass --allow-large-images "
            "to accept images in Pillow's warning band up to 20 pixels (twice the default limit)."
        )
        assert "DOS attack" not in outcome["reason"]
        success_out = tmp_path / "out-allow"
        run_cli(monkeypatch, input_dir, success_out, "--allow-large-images", "-f", "json")
        manifest = json.loads((success_out / "batch-manifest.json").read_text(encoding="utf-8"))
        jsonschema.validate(manifest, manifest_schema)
        assert manifest["options"]["allow_large_images"] is True
        assert manifest["summary"]["succeeded"] == 1
        data = json.loads((success_out / "warning.png_analysis.json").read_text())
        assert data["run_configuration"]["allow_large_images"] is True
        analysis_schema = json.loads(
            resources.files("color_analysis_tool")
            .joinpath("schemas/analysis-v2.json")
            .read_text(encoding="utf-8")
        )
        jsonschema.validate(data, analysis_schema)
        assert Image.MAX_IMAGE_PIXELS == 10

    def test_help_text_describes_limits_and_cooperative_budget(self):
        help_text = " ".join(cli._build_parser().format_help().split())
        assert "0 disables palette reduction" in help_text
        assert "analysis enriches at most 4096 colors" in help_text
        assert "Cooperative wall-clock budget" in help_text
        assert "Checked at phase boundaries: after open and convert" in help_text
        assert "after visible-color counting, before and after clustering" in help_text
        assert "cannot be interrupted mid-step" in help_text
        assert "decompression-bomb warning band" in help_text
        assert "up to twice that limit" in help_text
        assert "by default those images are rejected" in help_text
        assert "--max-pixels and --max-memory-mb budgets still apply" in help_text


# --- source verification ----------------------------------------------------


class TestVerifySourcesFlag:
    def test_verify_sources_flag(self, monkeypatch, capsys):
        run_cli(monkeypatch, "--verify-sources")
        output = capsys.readouterr().out
        assert "Source verification" in output
        assert "Sharma, Wu, and Dalal (2005)" in output
        assert "All reference checks passed." in output

    def test_verify_sources_failure_exits_1(self, monkeypatch, capsys):
        failed = (
            SourceVerification(
                method="CIEDE2000 pairs",
                source="test source",
                total=1,
                failures=("pair 1: expected 2.0, got 1.0",),
            ),
        )
        monkeypatch.setattr(cli, "verify_sources", lambda: failed)
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, "--verify-sources")
        assert exc_info.value.code == 1
        assert "FAIL pair 1: expected 2.0, got 1.0" in capsys.readouterr().out

    def test_missing_arguments_rejected(self, monkeypatch):
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch)
        assert exc_info.value.code == 2

    def test_missing_output_rejected(self, monkeypatch, red_image):
        with pytest.raises(SystemExit) as exc_info:
            run_cli(monkeypatch, red_image)
        assert exc_info.value.code == 2
