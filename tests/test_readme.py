"""Execute the CLI and Python examples in the README."""

import importlib.util
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from .helpers import bundled_profile_bytes

README = Path(__file__).resolve().parents[1] / "README.md"


def _fenced_blocks(language):
    """Return code from fenced blocks with the requested language."""
    pattern = re.compile(rf"```{language}\n(.*?)```", re.DOTALL)
    return pattern.findall(README.read_text(encoding="utf-8"))


def _image(path):
    """Create a small image and any missing parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (2, 2), (42, 157, 143)).save(path)


def _create_inputs(directory):
    """Create every input path used by the README examples."""
    for filename in ("photo.jpg", "path/to/image.jpg", "path/to/photo.jpg"):
        _image(directory / filename)
    scan = directory / "scan.tiff"
    Image.new("CMYK", (2, 2), (0, 128, 128, 0)).save(scan)
    for dirname in ("input/directory", "path/to/image/directory"):
        _image(directory / dirname / "photo.jpg")
    profile = directory / "path/to/source.icc"
    profile.parent.mkdir(parents=True, exist_ok=True)
    profile.write_bytes(bundled_profile_bytes())


def _cli_commands():
    """Extract command-line invocations from shell blocks."""
    commands = []
    for block in _fenced_blocks("bash"):
        for line in block.splitlines():
            line = line.strip()
            if line.startswith("color-analysis "):
                commands.append(shlex.split(line))
    return commands


@pytest.mark.parametrize("command", _cli_commands())
def test_readme_cli_example(command, tmp_path):
    """Run one documented CLI invocation with its declared input paths."""
    _create_inputs(tmp_path)
    result = subprocess.run(
        [sys.executable, "-m", "color_analysis_tool.cli", *command[1:]],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    if not command[1].startswith("--"):
        output = tmp_path / command[2]
        assert any(path.is_file() for path in output.rglob("*"))


def test_readme_python_examples(tmp_path, monkeypatch):
    """Run the general Python API blocks in one shared namespace."""
    _create_inputs(tmp_path)
    monkeypatch.chdir(tmp_path)
    namespace = {}
    for block in _fenced_blocks("python"):
        if "palette_df" not in block:
            exec(compile(block, "README.md", "exec"), namespace)
    assert namespace["hue_info"].colors
    assert namespace["result"].succeeded == 1
    assert namespace["ciede2000"] > 0


@pytest.mark.skipif(importlib.util.find_spec("pandas") is None, reason="pandas is not installed")
def test_readme_dataframe_example(tmp_path):
    """Run the DataFrame example when the optional extra is installed."""
    from color_analysis_tool import ImageAnalyzer

    _image(tmp_path / "photo.jpg")
    analyzer = ImageAnalyzer()
    namespace = {
        "analyzer": analyzer,
        "photo_info": analyzer.analyze_image(tmp_path / "photo.jpg"),
    }
    block = next(block for block in _fenced_blocks("python") if "palette_df" in block)
    exec(compile(block, "README.md", "exec"), namespace)
    assert not namespace["palette_df"].empty
