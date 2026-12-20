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
    for include in includes:
        relative = include.lstrip("/")
        source = project_root / relative
        if not source.exists():
            raise RuntimeError(f"Declared sdist input does not exist: {relative}")
        member = f"{root}/{relative}"
        if source.is_dir():
            present = any(name.startswith(f"{member}/") for name in members)
        else:
            present = member in members
        if not present:
            raise RuntimeError(f"Declared sdist input is absent from the archive: {relative}")


def _check_wheel(directory: Path) -> None:
    """Check package modules and data files in the built wheel."""
    wheel = _artifact(directory, ".whl")
    with zipfile.ZipFile(wheel) as archive:
        members = set(archive.namelist())
    required = (
        "color_analysis_tool/__init__.py",
        "color_analysis_tool/py.typed",
        "color_analysis_tool/profiles/ISOcoated_v2_eci.icc",
        "color_analysis_tool/schemas/analysis-v1.json",
        "color_analysis_tool/schemas/analysis-v2.json",
        "color_analysis_tool/schemas/batch-manifest-v1.json",
    )
    for member in required:
        if member not in members:
            raise RuntimeError(f"Required wheel member is absent: {member}")
    print(f"Wheel package data verified: {wheel.name}")


def main() -> None:
    """Validate both distributions in a build output directory."""
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python scripts/check_dist.py DIST_DIRECTORY")
    directory = Path(sys.argv[1]).resolve()
    project_root = Path(__file__).resolve().parents[1]
    _check_sdist(directory, project_root)
    _check_wheel(directory)


if __name__ == "__main__":
    main()
