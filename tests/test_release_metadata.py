"""Consistency checks for release versions and DOI roles."""

import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONCEPT_DOI = "10.5281/zenodo.17848058"
PREVIOUS_VERSION_DOI = "10.5281/zenodo.25454412"
ZENODO_DOI_PATTERN = re.compile(r"10\.5281/zenodo\.\d+")


def test_release_versions_and_dates_match():
    with (ROOT / "pyproject.toml").open("rb") as stream:
        version = tomllib.load(stream)["project"]["version"]
    citation = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    zenodo = json.loads((ROOT / ".zenodo.json").read_text(encoding="utf-8"))
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    security = (ROOT / "SECURITY.md").read_text(encoding="utf-8")

    assert re.findall(r'(?m)^\s*version: "([^"]+)"$', citation) == [version, version]
    assert zenodo["version"] == version
    release_line = ".".join(version.split(".")[:2])
    assert re.search(rf"\|\s*{re.escape(release_line)}\.x\s*\|\s*Yes\s*\|", security)
    assert re.search(rf"\|\s*<\s*{re.escape(release_line)}\s*\|\s*No\s*\|", security)
    release_match = re.search(
        rf"(?m)^## \[{re.escape(version)}\] - (\d{{4}}-\d{{2}}-\d{{2}})$",
        changelog,
    )
    assert release_match is not None
    assert re.findall(r'(?m)^\s*date-released: "([^"]+)"$', citation) == [
        release_match.group(1),
        release_match.group(1),
    ]


def test_doi_roles_are_explicit_and_consistent():
    citation = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    zenodo = json.loads((ROOT / ".zenodo.json").read_text(encoding="utf-8"))

    assert re.findall(r'(?m)^\s*doi: "([^"]+)"$', citation) == [CONCEPT_DOI, CONCEPT_DOI]
    assert f"Cite version {zenodo['version']} using concept DOI {CONCEPT_DOI}" in citation
    assert f"previous-version DOI is {PREVIOUS_VERSION_DOI}" in citation
    assert (
        f"[![Concept DOI](https://zenodo.org/badge/DOI/{CONCEPT_DOI}.svg)]"
        f"(https://doi.org/{CONCEPT_DOI})" in readme
    )
    assert f"badge/DOI/{PREVIOUS_VERSION_DOI}" not in readme
    assert (
        f"Use the [concept DOI](https://doi.org/{CONCEPT_DOI}) "
        f"for version {zenodo['version']}" in readme
    )
    assert (
        f"a version-specific DOI can be added after Zenodo registers the "
        f"{zenodo['version']} archive" in readme
    )
    assert f"version      = {{{zenodo['version']}}}" in readme
    assert f"doi          = {{{CONCEPT_DOI}}}" in readme
    assert PREVIOUS_VERSION_DOI in readme
    assert "previous-version relation" in readme
    previous = [
        item["identifier"]
        for item in zenodo["related_identifiers"]
        if item["relation"] == "isNewVersionOf"
    ]
    assert previous == [f"https://doi.org/{PREVIOUS_VERSION_DOI}"]
    assert set(ZENODO_DOI_PATTERN.findall(citation + readme)) == {
        CONCEPT_DOI,
        PREVIOUS_VERSION_DOI,
    }
    assert CONCEPT_DOI != PREVIOUS_VERSION_DOI
