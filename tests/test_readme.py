"""Execute the CLI and Python examples in the README."""

import importlib.util
import json
import re
import shlex
import subprocess
import sys
from importlib import resources
from pathlib import Path

import jsonschema
import pytest
from PIL import Image

from color_analysis_tool.provenance import ANALYSIS_ASSUMPTIONS, ANALYSIS_LIMITATIONS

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
    logo = directory / "logo.png"
    Image.new("RGBA", (2, 2), (0, 0, 255, 128)).save(logo)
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


def test_readme_json_examples_match_schema_and_shared_disclosures():
    """Validate documented JSON examples and their run configuration fields."""
    blocks = [json.loads(block) for block in _fenced_blocks("json")]
    analysis_documents = [block for block in blocks if "schema_version" in block]
    token_documents = [block for block in blocks if "$metadata" in block]
    assert len(analysis_documents) == 1
    assert len(token_documents) == 1
    analysis = analysis_documents[0]
    metadata = token_documents[0]["$metadata"]
    schema = json.loads(
        resources.files("color_analysis_tool")
        .joinpath("schemas/analysis-v2.json")
        .read_text(encoding="utf-8")
    )
    jsonschema.validate(analysis, schema)
    config = analysis["run_configuration"]
    assert metadata["run_configuration"] == config
    assert config["allow_large_images"] is False
    assert config["max_pixels"] is None
    assert config["max_memory_mb"] is None
    assert config["time_budget_seconds"] is None
    assert config["analysis_truncation"] is None
    assert analysis["limitations"] == list(ANALYSIS_LIMITATIONS)
    assert analysis["assumptions"] == list(ANALYSIS_ASSUMPTIONS)
    assert metadata["limitations"] == list(ANALYSIS_LIMITATIONS)
    assert metadata["assumptions"] == list(ANALYSIS_ASSUMPTIONS)


def test_readme_text_example_includes_run_configuration_limits():
    """Show the new budgets and large-image opt-in in the text example."""
    lines = [
        line
        for block in _fenced_blocks("text")
        for line in block.splitlines()
        if line.startswith("Run Configuration:")
    ]
    assert len(lines) == 1
    for field in (
        "max_pixels=none",
        "max_memory_mb=none",
        "time_budget_seconds=none",
        "analysis_truncation=none",
        "allow_large_images=False",
    ):
        assert field in lines[0]


def test_readme_documents_guardrails_and_cooperative_budget():
    """Keep the documented guardrails and limitations in sync with behavior."""
    text = README.read_text(encoding="utf-8")
    for phrase in (
        "--allow-large-images",
        "`Image.MAX_IMAGE_PIXELS` is never modified",
        "never modifies `Image.MAX_IMAGE_PIXELS`",
        "warning band",
        "rejected by default",
        "process-wide",
        "cooperative",
        "cannot be interrupted mid-step",
        "after open and convert",
        "0 disables palette reduction",
        "enriches at most 4096 colors",
        "File exports truncate output to 1000 colors when an analysis yields more; "
        "DataFrame exports are not subject to the file-export cap and can contain up to "
        "4096 colors.",
    ):
        assert phrase in text
