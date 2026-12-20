"""Tests for local quality-check scripts."""

import importlib.util
import io
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_script = _load_script("check")
check_dist = _load_script("check_dist")


def test_full_gate_accepts_no_arguments(monkeypatch):
    calls = []
    monkeypatch.setattr(check_script, "CHECK_NAMES", ("lint", "codespell", "dist"))
    monkeypatch.setattr(check_script, "_run", calls.append)
    monkeypatch.setattr(check_script, "_codespell", lambda: calls.append("codespell"))
    monkeypatch.setattr(check_script, "_check_distributions", lambda: calls.append("dist"))
    monkeypatch.setattr(sys, "argv", ["scripts/check.py"])

    check_script.main()

    assert len(calls) == 3
    assert calls[0][1:3] == ("-m", "ruff")
    assert calls[1:] == ["codespell", "dist"]


def test_named_check_runs_only_requested_command(monkeypatch):
    calls = []
    monkeypatch.setattr(check_script, "_run", calls.append)
    monkeypatch.setattr(sys, "argv", ["scripts/check.py", "lint"])

    check_script.main()

    assert len(calls) == 1
    assert calls[0][1:3] == ("-m", "ruff")


def test_unknown_check_is_rejected(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["scripts/check.py", "unknown"])

    with pytest.raises(SystemExit) as exc_info:
        check_script.main()

    assert exc_info.value.code == 2


def test_help_lists_supported_checks(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["scripts/check.py", "--help"])

    with pytest.raises(SystemExit) as exc_info:
        check_script.main()

    assert exc_info.value.code == 0
    output = capsys.readouterr().out
    for name in check_script.CHECK_NAMES:
        assert name in output


def _write_sdist(path, root, members):
    with tarfile.open(path, "w:gz") as archive:
        for name, content in members.items():
            encoded = content.encode()
            info = tarfile.TarInfo(f"{root}/{name}")
            info.size = len(encoded)
            archive.addfile(info, io.BytesIO(encoded))


def _write_wheel(path, members):
    with zipfile.ZipFile(path, "w") as archive:
        for member in members:
            archive.writestr(member, "content")


def _sdist_project(tmp_path):
    project_root = tmp_path / "project"
    package = project_root / "pkg"
    package.mkdir(parents=True)
    (project_root / "pyproject.toml").write_text(
        '[tool.hatch.build.targets.sdist]\ninclude = ["/pkg"]\n',
        encoding="utf-8",
    )
    return project_root, package


def test_sdist_requires_every_declared_source_file(tmp_path):
    project_root, package = _sdist_project(tmp_path)
    (package / "present.py").write_text("present", encoding="utf-8")
    (package / "missing.py").write_text("missing", encoding="utf-8")
    artifacts = tmp_path / "dist"
    artifacts.mkdir()
    _write_sdist(
        artifacts / "demo-1.0.0.tar.gz",
        "demo-1.0.0",
        {"pkg/present.py": "present"},
    )

    with pytest.raises(RuntimeError) as exc_info:
        check_dist._check_sdist(artifacts, project_root)

    assert "demo-1.0.0/pkg/missing.py" in str(exc_info.value)


def test_wheel_reports_missing_and_unexpected_package_members(tmp_path):
    source = tmp_path / "project" / "src" / "color_analysis_tool"
    source.mkdir(parents=True)
    (source / "__init__.py").write_text("init", encoding="utf-8")
    (source / "cli.py").write_text("cli", encoding="utf-8")
    artifacts = tmp_path / "dist"
    artifacts.mkdir()
    _write_wheel(
        artifacts / "demo-1.0.0-py3-none-any.whl",
        ["color_analysis_tool/__init__.py", "color_analysis_tool/extra.py"],
    )

    with pytest.raises(RuntimeError) as exc_info:
        check_dist._check_wheel(artifacts, tmp_path / "project")

    message = str(exc_info.value)
    assert "color_analysis_tool/cli.py" in message
    assert "color_analysis_tool/extra.py" in message


def test_wheel_accepts_source_parity_and_generated_metadata(tmp_path):
    source = tmp_path / "project" / "src" / "color_analysis_tool"
    cache = source / "__pycache__"
    cache.mkdir(parents=True)
    (source / "__init__.py").write_text("init", encoding="utf-8")
    (source / "cli.py").write_text("cli", encoding="utf-8")
    (cache / "cli.pyc").write_bytes(b"generated")
    (source / "debug.log").write_text("ignored", encoding="utf-8")
    artifacts = tmp_path / "dist"
    artifacts.mkdir()
    _write_wheel(
        artifacts / "demo-1.0.0-py3-none-any.whl",
        [
            "color_analysis_tool/__init__.py",
            "color_analysis_tool/cli.py",
            "color_analysis_tool-4.1.0.dist-info/METADATA",
        ],
    )

    check_dist._check_wheel(artifacts, tmp_path / "project")
