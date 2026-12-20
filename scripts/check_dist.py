"""Validate source and wheel distribution contents."""

import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path


def _artifact(directory: Path, suffix: str) -> Path:
    """Return the only artifact with the requested suffix."""
    artifacts = list(directory.glob(f"*{suffix}"))
    if len(artifacts) != 1:
        raise RuntimeError(
            f"Expected one *{suffix} artifact in {directory}, found {len(artifacts)}"
        )
    return artifacts[0]


def _source_files(source: Path) -> set[Path]:
    """Return source files, excluding generated caches and OS artifacts."""
    generated_directories = {"__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache"}
    return {
        path
        for path in source.rglob("*")
        if path.is_file()
        and not generated_directories.intersection(path.parts)
        and path.name != ".DS_Store"
        and path.suffix not in {".pyc", ".pyo", ".log"}
    }


def _check_sdist(directory: Path, project_root: Path) -> None:
    """List the sdist and check every declared input against its members."""
    sdist = _artifact(directory, ".tar.gz")
    root = sdist.name[: -len(".tar.gz")]
    with tarfile.open(sdist, "r:gz") as archive:
        members = {member.name for member in archive.getmembers()}

    print(f"Source distribution contents: {sdist.name}")
    for member in sorted(members):
        print(f"  {member}")

    with (project_root / "pyproject.toml").open("rb") as stream:
        config = tomllib.load(stream)
    includes = config["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]
    missing: set[str] = set()
    for include in includes:
        relative = include.lstrip("/")
        source = project_root / relative
        if not source.exists():
            raise RuntimeError(f"Declared sdist input does not exist: {relative}")
        if source.is_dir():
            missing.update(
                f"{root}/{path.relative_to(project_root).as_posix()}"
                for path in _source_files(source)
                if f"{root}/{path.relative_to(project_root).as_posix()}" not in members
            )
        elif f"{root}/{relative}" not in members:
            missing.add(f"{root}/{relative}")
    if missing:
        raise RuntimeError(f"Declared sdist files are absent from the archive: {sorted(missing)}")


def _check_wheel(directory: Path, project_root: Path) -> None:
    """Compare wheel package members with source files, excluding metadata."""
    wheel = _artifact(directory, ".whl")
    with zipfile.ZipFile(wheel) as archive:
        members = set(archive.namelist())
    source = project_root / "src" / "color_analysis_tool"
    expected = {
        f"color_analysis_tool/{path.relative_to(source).as_posix()}"
        for path in _source_files(source)
    }
    actual = {
        name
        for name in members
        if name.startswith("color_analysis_tool/") and not name.endswith("/")
    }
    missing = expected - actual
    unexpected = actual - expected
    if missing or unexpected:
        raise RuntimeError(
            f"Wheel package content mismatch: missing={sorted(missing)}, "
            f"unexpected={sorted(unexpected)}"
        )
    print(f"Wheel package contents verified: {wheel.name} ({len(actual)} files)")


def main() -> None:
    """Validate both distributions in a build output directory."""
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python scripts/check_dist.py DIST_DIRECTORY")
    directory = Path(sys.argv[1]).resolve()
    project_root = Path(__file__).resolve().parents[1]
    _check_sdist(directory, project_root)
    _check_wheel(directory, project_root)


if __name__ == "__main__":
    main()
