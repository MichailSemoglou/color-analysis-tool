# Contributing

Contributions are welcome, whether or not you write code. Feature
suggestions, bug reports, reproducible examples, test images with clear
provenance, standards references, and documentation corrections are useful
contributions. Participation is governed by the
[Code of Conduct](CODE_OF_CONDUCT.md).

## Suggesting Changes

Open an issue on GitHub for a feature suggestion, behavior change, or
documentation improvement. A useful suggestion describes:

- The problem, use case, or question that prompted the request.
- A concrete example, such as an image, command, or input value.
- The current behavior and the expected result.
- Any relevant standard, paper, or sibling project.
- Whether you can share a licensed fixture or test case, or review the
  resulting output.

The maintainer reviews suggestions against the roadmap and scope, then
implements accepted work. Acceptance does not carry a delivery date, and
not every suggestion fits this repository or the research core. Ideas that
belong in ChromaSpec, Renoir, or another sibling project will be redirected
there.

## Development Setup

1. Fork and clone the repository:

   ```bash
   git clone https://github.com/MichailSemoglou/color-analysis-tool.git
   cd color-analysis-tool
   ```

2. Create a virtual environment and install the development dependencies:

   ```bash
   python -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate
   python -m pip install --upgrade pip setuptools
   pip install -e ".[dev]"
   ```

3. Run the checks CI enforces before committing:

   ```bash
   python scripts/check.py
   ```

The gate runs Ruff lint and formatting, mypy, codespell, tests with branch
coverage, distribution builds and content checks, Twine metadata validation,
and `pip-audit`. Build artifacts go to a temporary directory that is removed
after the run. Append `lint`, `format`, `mypy`, `codespell`, `test`, `dist`,
or `audit` to run one step, or use `python scripts/check.py --help` to list
these names.

The test suite builds synthetic in-memory images, so no fixture files are
needed. New behavior needs new tests, and CI fails below 100% coverage.
Doctests, README CLI examples, and README Python examples run as part of the
test suite. Clean-install CI legs cover the base and pandas extras, while the
Docker smoke job covers the container example.

## Documentation Style

Docstrings follow the convention used throughout the package: a short
summary line, then `Args`, `Returns`, and `Raises` sections where
applicable. When implementing a standardized method, cite the source
specification or paper in the docstring (for example WCAG 2.2 success
criterion numbers, Sharma et al. 2005, or Ottosson 2020). Docstrings and
comments stay plain ASCII.

## Pull Requests

Code contributions are welcome for bug fixes, tests, documentation,
fixtures, and accepted features. Open an issue before implementing a
substantial change or a roadmap item so scope and approach can be agreed
first.

- Open one pull request per logical change, with a short description of
  what changed and why.
- Add or update tests for any behavior change. CI runs on every pull
  request and must pass.
- The maintainer takes care of changelog entries, versioning, and release
  notes.

## Release Maintenance

Before a release, refresh `requirements.lock` from a clean runtime installation
and test the Docker workflow. After Zenodo registers the release archive, update
`CITATION.cff`, the README citation text, and the BibTeX example with the
version-specific DOI.

## Reporting Bugs and Security Issues

Bug reports go to GitHub Issues using the same concrete detail as
suggestions: what happened, what was expected, the smallest input that
reproduces the problem, and the Python version, operating system, and
package version. For image-related reports, include dimensions, color mode,
and ICC profile details when available. Report security vulnerabilities
through the private channel in `SECURITY.md`, never in a public issue.
