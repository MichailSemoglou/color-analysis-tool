"""Run the same quality checks as the development CI matrix."""

import argparse
import shlex
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CHECK_NAMES = ("lint", "format", "mypy", "codespell", "test", "dist", "audit")


def _run(command: Sequence[str]) -> None:
    """Run one check from the project root and print its command."""
    print(f"+ {shlex.join(command)}", flush=True)
    subprocess.run(command, cwd=PROJECT_ROOT, check=True)


def _check_distributions() -> None:
    """Build and validate distributions without leaving build artifacts."""
    with tempfile.TemporaryDirectory(prefix=".qa-dist-", dir=PROJECT_ROOT) as temp_dir:
        output = Path(temp_dir)
        _run((sys.executable, "-m", "build", "--outdir", str(output)))
        _run((sys.executable, "scripts/check_dist.py", str(output)))
        artifacts = [str(path) for path in output.iterdir() if path.is_file()]
        _run((sys.executable, "-m", "twine", "check", *artifacts))


def _codespell() -> None:
    """Check source and published text for spelling errors."""
    _run(
        (
            sys.executable,
            "-m",
            "codespell_lib",
            "src",
            "tests",
            "scripts",
            ".github/workflows",
            ".github/ISSUE_TEMPLATE",
            ".github/dependabot.yml",
            ".github/pull_request_template.md",
            "README.md",
            "CHANGELOG.md",
            "CONTRIBUTING.md",
            "CODE_OF_CONDUCT.md",
            "MIGRATION.md",
            "REFERENCES.md",
            "SECURITY.md",
            "CITATION.cff",
            "pyproject.toml",
        )
    )


def main() -> None:
    """Run selected checks, or the full gate when no checks are named."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checks", nargs="*", help=f"checks to run: {', '.join(CHECK_NAMES)}")
    args = parser.parse_args()
    unknown = [check for check in args.checks if check not in CHECK_NAMES]
    if unknown:
        choices = ", ".join(repr(name) for name in CHECK_NAMES)
        parser.error(f"invalid choice: {unknown[0]!r} (choose from {choices})")
    commands = {
        "lint": (sys.executable, "-m", "ruff", "check", "src", "tests", "scripts"),
        "format": (sys.executable, "-m", "ruff", "format", "--check", "src", "tests", "scripts"),
        "mypy": (sys.executable, "-m", "mypy", "src/color_analysis_tool"),
        "test": (sys.executable, "-m", "pytest"),
        # CVE-2026-137940 has no fixed Pillow release yet and the package does not
        # use ImageMath. Remove this ignore once a patched Pillow version exists.
        "audit": (
            sys.executable,
            "-m",
            "pip_audit",
            "--ignore-vuln",
            "CVE-2026-137940",
        ),
    }
    for check in args.checks or CHECK_NAMES:
        if check == "codespell":
            _codespell()
        elif check == "dist":
            _check_distributions()
        else:
            _run(commands[check])


if __name__ == "__main__":
    main()
