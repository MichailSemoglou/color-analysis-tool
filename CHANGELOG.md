# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [4.2.0] - 2026-12-28

### Added

- Shared `limitations` and `assumptions` lists in analysis JSON, design-token `$metadata`, DataFrame `attrs`, and batch manifests, exposed as optional additive properties in the packaged analysis `2.0` and manifest `1.0` schemas
- WCAG context in JSON and token contrast entries (`background`, `scope`, and `thresholds`) plus `wcag_scope`, `wcag_aa_threshold`, `wcag_aaa_threshold`, and `apca_status` DataFrame columns
- `alpha_policy` (`visible` default or `composite`) and `background` hex color options on `ImageAnalyzer.analyze_image` and `batch_process`, with `--alpha-policy` and `--background` CLI flags; `composite` blends pixels with nonzero alpha over the declared background before palette weighting, WCAG contrast, and APCA contrast, while fully transparent pixels remain excluded in both policies
- The effective `alpha_policy` and `background` in `RunConfiguration`, analysis JSON, design-token `$metadata`, text run configuration summaries, CSS and Tailwind headers, DataFrame `attrs`, and batch manifest options, exposed as optional additive properties in the packaged analysis `2.0` and manifest `1.0` schemas
- `alpha_policy` and `background` DataFrame columns, bringing the tabular export to 38 columns
- `max_pixels`, `max_memory_mb`, and `time_budget_seconds` budget options on `ImageAnalyzer.analyze_image` and `batch_process`, with `--max-pixels`, `--max-memory-mb`, and `--time-budget-seconds` CLI flags; pixel and memory caps are checked after the lazy header read and before decoding, the package never modifies `Image.MAX_IMAGE_PIXELS`, oversized images raise the exported `ImageLimitError` (or log and return `None` unless `_raise_errors=True`), and time budgets are cooperative checks at phase boundaries (after open and convert, after visible-color counting, before and after clustering, and before, during, and after color enrichment)
- `ImageLimitError` (a subclass of `OSError`) exported from the package root and `color_analysis_tool.analyzer`, with messages that name the actual pixel count, effective limit, source of the limit, and a concrete next step without Pillow’s raw decompression-bomb wording
- `allow_large_images` (default `False`) on `analyze_image`, `batch_process`, `RunConfiguration`, run configuration outputs, and batch manifest options, with the `--allow-large-images` CLI flag; warning-band images above Pillow’s default pixel limit are rejected by default and accepted up to twice that limit when opted in, while images above the hard threshold still fail and explicit budgets still apply
- `analysis_truncation` in the run configuration recording the 4096-color analysis cap when `max_colors=0` faces more unique visible colors, with weights still measured against all visible pixels
- Optional additive `max_pixels`, `max_memory_mb`, `time_budget_seconds`, `analysis_truncation`, and `allow_large_images` properties in the packaged analysis `2.0` schema, and optional additive budget and `allow_large_images` properties in the manifest `1.0` schema

### Changed

- Plain-text reports state the normal-text WCAG scope and thresholds (AA 4.5:1, AAA 7.0:1) on each contrast line and label harmony candidates with the fixed-offset OkLCh or v1 HSV engine
- CSS reports include a header comment stating the normal-text WCAG scope and thresholds (AA 4.5:1, AAA 7.0:1) and noting that large-text and non-text thresholds are not evaluated
- README feature and output documentation describes the qualified WCAG verdicts, fixed-offset harmony candidates, experimental APCA status, and shared limitations and assumptions
- The citation abstract describes fixed-offset OkLCh harmony candidates, WCAG 2.2 normal-text contrast verdicts, and experimental APCA Lc values
- Analysis assumptions are policy-specific: composite reports name the declared background before palette weighting and contrast, visible reports keep the raw-RGB wording, and the contrast limitation no longer lists alpha compositing as unevaluated
- README alpha policy documentation adds the `visible` and `composite` behavior, composite CLI and Python examples, 38-column DataFrame details, and updated run configuration and output examples
- Unbounded analysis (`max_colors=0`) enriches at most 4096 colors before per-color CMYK, OkLCh, contrast, and harmony computation, in both the perceptual and legacy extractors
- Images in the Pillow decompression-bomb warning band are rejected by default with a clear `ImageLimitError` message that names `--allow-large-images`, including when an explicit pixel or memory budget is tighter than Pillow’s default limit or when warning filters raise `DecompressionBombWarning` as an exception; single-image analysis logs the error and returns `None`, and batch processing records a failed outcome with that reason and continues. Images above twice Pillow’s default limit always fail, and `Image.MAX_IMAGE_PIXELS` is never modified.
- WebP canvas dimensions are parsed from the leading RIFF header bytes and checked against the effective limit before `Image.open` creates the decoder and allocates the canvas; the post-open size check remains for every format, and canvases above twice Pillow’s default limit keep Pillow’s hard-limit error path
- `extract_palette` rejects `k` above the exported `MAX_K` (256) with `ValueError`
- CLI `--colors` help states that `0` disables palette reduction and analysis enriches at most 4096 colors, plain-text run configuration summaries label the analysis cap as the most frequent colors, and the analysis truncation limitation distinguishes the 4096-color analysis cap, 1000-color file-export cap, and untruncated DataFrame exports of up to 4096 colors
- README documents the budget options, the effective pixel limit and warning-band opt-in, the composite alpha peak memory overhead (also noted in CLI `--max-memory-mb` help, the analysis schema description, and `max_memory_mb` docstrings), the process-wide warning-filter caveat, the cooperative time-budget checkpoints, the 4096-color analysis cap and DataFrame export behavior, and Docker container resource limits; SECURITY.md covers the effective pixel limit, explicit budget tightening, warning-band opt-in, the process-wide warning-filter caveat, the 4096-color cap, DataFrame exports, and cooperative time-budget checkpoints
- SECURITY.md documents the unfixed Pillow advisory CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9), an integer overflow in `ImageMath` integer division and modulo on mode `I` images; the package does not use `ImageMath`, so accepted inputs do not reach the affected operators, and the `pip-audit` ignore remains until a fixed Pillow release is published

## [4.1.0] - 2026-12-20

### Added

- Batch runs return per-input outcomes with failure reasons and skipped counts, write a schema-versioned `batch-manifest.json` with tool version, options, inputs, and outcomes, and preserve interrupted-run manifests
- The CLI and Python API accept `--fail-fast` and `fail_fast=True`, respectively, stopping after the first batch failure and marking remaining supported inputs as skipped
- Successful batch outcomes record every output file’s relative path and SHA-256 checksum in the run manifest

### Changed

- The `color_analysis_tool.clustering` and `color_analysis_tool.exporters` compatibility modules are deprecated for removal in 5.0, and private helper names no longer appear in public `__all__` lists

### Fixed

- Clarify palette-reduction CLI help text
- Multi-file token exports restore overwritten files and remove newly created files when any replacement fails, preventing mixed output bundles
- Source checkouts without installed package metadata read the project version from `pyproject.toml` instead of recording `unknown`

## [4.0.0] - 2026-12-18

### Added

- Analysis JSON, design-token `$metadata`, and DataFrame `attrs` carry the effective run configuration: extractor, harmony engine, CMYK method, distance metric and CAM16 viewing conditions, `max_colors`, `k`, seed, merge threshold, sample cap, auto-palette threshold and size, sort order, and truncation
- `input_profile` and `cmyk_profile` are provenance records with `display_name`, `source` (`embedded`, `explicit`, or `assumed`), and SHA-256 for file-based profiles, including the bundled FOGRA39 profile
- Packaged `analysis-v2.json` JSON Schema; `analysis-v1.json` is retained unchanged for archived 1.0 documents
- `ProfileRecord`, `TruncationRecord`, and `RunConfiguration` exported from the top-level package
- Python 3.14 support, tested in CI and declared in package classifiers

### Changed

- **BREAKING**: Analysis JSON bumps `schema_version` from `1.0` to `2.0`; in analysis JSON and design-token `$metadata`, `input_profile` and `cmyk_profile` change from strings to provenance records, and `sorted_by` and `truncated_from` move under `run_configuration`; see [MIGRATION.md](MIGRATION.md) for the migration path
- **BREAKING**: `ImageInfo.input_profile` and `ImageInfo.cmyk_profile` change from strings to `ProfileRecord` objects; use `.display_name` for the previous display label
- pandas DataFrame exports attach schema, file, profile, and run-configuration metadata to `DataFrame.attrs` while keeping the same color columns
- Custom profile labels use the profile basename rather than the full supplied path; text and CSS reports show the sanitized display name and source in square brackets, and text reports include a compact run configuration summary

### Fixed

- WCAG contrast ratios in text, JSON, design-token, CSS, and DataFrame outputs no longer round across the AA or AAA threshold while the reported conformance flag remains false
- `rgb_to_cmyk_batch` validates the method, LittleCMS availability, and the ICC profile before returning early for empty input; unreadable or unparseable custom profiles raise `OSError`, and profiles that cannot build an sRGB to CMYK transform raise `ValueError`
- `extract_palette` raises `ValueError` for malformed RGB keys, including entries whose count is zero
- `ViewingConditions` rejects wrong-length white points and non-positive or non-finite CAT16-adapted white points; CAM16-UCS conversions raise `ValueError` when colorfulness leaves the compression domain
- `ProfileRecord` rejects unknown `source` values and malformed or non-lowercase `sha256` digests with `ValueError`
- `clean_profile_name` replaces non-printable characters with spaces so profile names do not lose word boundaries
- `format_verification_report` reports that no reference checks were run when the result list is empty instead of claiming all reference checks passed
- Atomic report writes keep LF line endings unchanged, preserve existing file permissions without changing the process umask, and sanitize nested comment terminators in display names
- `ImageAnalyzer.analyze_image` documents the `ValueError`, `OSError`, and `RuntimeError` conditions of profile handling

## [3.4.0] - 2026-12-16

### Added

- `save_analysis(..., output_format='dataframe')` returns a pandas DataFrame with one row per palette color and flat RGB, CMYK, weight, OKLab, OkLCh, CIELAB, CIE XYZ, WCAG 2.2, and APCA columns; no files are written
- `pandas` is an optional dependency, installable with `pip install "color-analysis-tool[pandas]"`; the base install keeps Pillow and tqdm as its only runtime requirements
- `batch_process` raises `ValueError` for `output_format='dataframe'`, which is only available from the single-image `save_analysis` call
- `batch_process` returns a `BatchResult` summary, exported from the top-level package, with the number of supported files found, files written, and failed paths; it validates its options and input directory up front and raises `FileNotFoundError` or `NotADirectoryError` before processing
- `ImageInfo.sort_by` records the sorting criterion used during analysis; `save_analysis` defaults to it when `sort_by` is omitted
- `DEVICE_NAIVE_CMYK_PROFILE_NAME` labels outputs produced without an ICC profile

### Changed

- `save_analysis` validates `sort_by` before writing any files and raises `ValueError` for unsupported values, closing a path for arbitrary values to reach CSS, text, and JSON output
- `ImageInfo.cmyk_profile` records the full supplied path for a custom profile instead of only its basename, and reports the device-naive label when `cmyk_method='device_naive'`
- CSS custom-property and design-token outputs use ASCII separators and comments
- Text, JSON, and design-token exports stage content in temporary files and replace destinations with atomic renames; CSS export stages all three files before replacing any target
- The package no longer changes Pillow's global `Image.MAX_IMAGE_PIXELS` on import; Pillow's default limit applies
- `normalize_oklch` rounds hues and wraps values that round to 360 degrees back to 0
- `extract_palette` validates `k` and pixel counts, ignores zero-count entries, and returns an empty palette when no positive counts remain
- `wcag_contrast`, `apca_contrast`, `contrast_against`, `contrast_report`, `relative_luminance`, and the `color_spaces` conversion functions validate RGB input and raise `ValueError` for malformed channels
- `rgb_to_cmyk_batch` rejects unknown methods with `ValueError` and returns an empty list for empty input before requiring LittleCMS or an ICC profile
- `batch_process` continues after per-file failures and records them in `BatchResult.failed`; the CLI exits with status 1 when any file fails or no supported images are found, and with status 130 on interrupt
- CLI `--verbose` logs a traceback for unexpected errors

### Fixed

- `hex_to_rgb` raises `ValueError` for non-string input
- `_subsample` no longer divides by zero when a pixel count is zero
- Text output sanitizes the recorded CMYK profile label before embedding it in reports
- Fixed the package docstring color-space list to include CIELAB and CIE XYZ

## [3.3.0] - 2026-12-15

### Added

- `--verify-sources` reruns the published CIEDE2000, OKLab, WCAG 2.2, and APCA-W3 reference checks on demand, reports the source versions used, and exits with status 1 when a check fails
- Pure-Python CAM16 and CAM16-UCS (Li et al. 2017) with explicit viewing conditions, cross-checked against `colour-science`, plus a shared distance-metric interface for CIEDE2000 and CAM16-UCS in `color_spaces`
- `extract_palette` and near-duplicate cluster merging accept `distance="ciede2000"` (default) or `distance="cam16_ucs"`

## [3.2.0] - 2026-12-14

### Changed

- Hue, saturation, and brightness sorting now use OkLCh hue, chroma, and lightness respectively; hue remains ascending, while saturation and brightness remain descending

## [3.1.0] - 2026-12-13

### Added

- Color-managed ingestion with embedded and explicit ICC input profiles, FOGRA39 decoding for untagged CMYK images, and source-profile provenance in every output
- Analysis JSON records its schema and software versions; the matching JSON Schema is packaged as `color_analysis_tool/schemas/analysis-v1.json`
- Dockerfile and `requirements.lock` for a container with resolved runtime dependency versions

### Changed

- Citation metadata and the BibTeX example now use the version-specific Zenodo DOI

## [3.0.1] - 2026-12-13

### Fixed

- OkLCh gamut mapping now follows the CSS Color 4 binary search with local MINDE, including the initial clipped-color check and deltaEOK just-noticeable-difference refinement. Out-of-gamut palette and harmony colors can therefore retain more chroma where the specification permits it. Non-finite coordinates and negative chroma now raise `ValueError` instead of risking a non-terminating search

## [3.0.0] - 2026-12-12

### Changed

- **BREAKING**: Python 3.10 support is removed; the minimum supported Python version is now 3.11, and the Pillow security floor is 13.0.0
- Reorganized palette extraction, color conversion, harmony, and exporter implementations into the `extractors`, `color_spaces`, `harmonics`, and `io` subpackages; existing import paths and runtime behavior remain unchanged through compatibility shims
- Raised the Black development requirement to 26.10.1 to exclude releases with known vulnerabilities

## [2.0.1] - 2026-09-02

### Fixed

- Cluster representative colors no longer clip out-of-gamut centroids: a centroid averaged from in-gamut colors can still fall outside sRGB, and clipping shifted its hue. Centroids now convert through OkLCh and reduce chroma until they fit, the same CSS Color 4 gamut mapping the harmony engine uses
- README example outputs: corrected the fourth tetradic harmony of `#2a9d8f` to `RGB(158, 136, 57)` instead of `RGB(158, 146, 60)`

### Added

- `oklab_to_oklch` conversion in the `color_spaces` module, exact for out-of-gamut inputs

## [2.0.0] - 2026-09-01

The perceptual core release: palette extraction, harmony computation, and CMYK conversion move to perceptually uniform color science (OKLab, OkLCh, ICC color management), and an accessibility report joins the text, JSON, and design-token outputs. See [MIGRATION.md](MIGRATION.md) for upgrade notes.

### Changed

- **BREAKING**: `ColorInfo.frequency` renamed to `ColorInfo.weight`; the JSON field is renamed likewise, and text reports label it Weight
- **BREAKING**: the default palette extractor is now deterministic k-means++ clustering in OKLab with visible-pixel coverage weights and near-duplicate cluster merging at CIEDE2000 2.2; the v1 pipeline (exact counting with median-cut quantization) remains available via `--extractor legacy`
- **BREAKING**: harmonies are now computed by hue rotation in OkLCh with hue-preserving gamut mapping; the HSV engine remains available via `--harmony-engine hsv_legacy`
- **BREAKING**: CMYK values are now ICC-based, converting from sRGB through the bundled FOGRA39 profile (ISO Coated v2, ECI) with perceptual rendering intent; the previous undercolor-removal formula remains available as `method="device_naive"` on `rgb_to_cmyk`
- **BREAKING**: `--format css` now emits `{name}_tailwind.css` (a Tailwind CSS v4 `@theme` block with OkLCh values) instead of the v3 `{name}_tailwind.js` config snippet
- **BREAKING**: the JSON schema replaces `frequency` with `weight` and adds per-color `oklch`, `wcag`, and `apca` fields plus a top-level `cmyk_profile` field
- `--colors auto` under the perceptual extractor now reduces high-color images to a bounded 32-color palette by clustering instead of median-cut quantization
- The package description (PyPI summary) was rewritten for the v2 scope: palette extraction, harmony analysis, and design-token export
- CI now lints docstrings with ruff (Google convention), runs doctests under pytest, and enforces a 100% coverage floor including branch coverage (previously 90%, line coverage only)

### Added

- Perceptual palette engine: seeded, deterministic k-means++ in OKLab (Ottosson 2020) with exact visible-pixel coverage weights and near-duplicate merging at CIEDE2000 2.2 (Sharma et al. 2005), roughly one just-noticeable difference
- Perceptual harmonies: OkLCh hue rotation with hue-preserving chroma reduction by binary search until colors fit the sRGB gamut
- Accessibility report: WCAG 2.2 contrast ratios with AA/AAA labels against white, black, and the dominant color, plus APCA Lc values clearly labeled as experimental and non-normative, in text, JSON, and design-token JSON outputs; the CSS custom-properties file carries the white and black ratios
- OkLCh values in text and JSON reports, as CSS custom properties (`--color-N-oklch`), in the design token `$extensions`, and as the value notation of the Tailwind v4 `@theme` artifact
- Extended color space conversions on `ColorConverter`: `rgb_to_oklab`, `rgb_to_oklch`, `rgb_to_xyz`, `rgb_to_lab`
- `--cmyk-profile PATH` for custom ICC destination profiles; the profile used is recorded in JSON output and text reports
- `--cmyk-method device_naive` (CLI) and `cmyk_method=` (API) make the v1 CMYK formula selectable end to end
- `ColorConverter.rgb_to_cmyk_batch` converts a whole palette in one ICC transform; `analyze_image` now uses it, cutting per-image conversion time from one transform per color to one per image
- New `color_spaces`, `clustering`, and `accessibility` modules holding the perceptual color math, the palette engine, and the contrast metrics
- Bundled ISO Coated v2 (ECI) ICC profile under `color_analysis_tool/profiles/`, with attribution, license note, and checksum
- Tests for the new engines and output fields (329 total)

### Fixed

- On a weight tie, the dominant color no longer depends on the display sort order; it is resolved on the deterministic weight order, with the lowest RGB winning the tie

## [1.4.0] - 2026-08-23

### Added

- `--colors auto` is now the default palette mode: images with at most 256 unique visible colors are analyzed faithfully; above that threshold the palette is quantized to a bounded 32 colors and the decision is logged. Explicit `-c N` (1-256) and `-c 0` (no quantization) are unchanged
- Exporters now cap output at 1000 colors per report with a visible truncation note, guarding against unbounded output from `max_colors=0` runs on high-color images
- CONTRIBUTING.md with development setup and pull request guidelines

## [1.3.0] - 2026-08-22

### Fixed

- Dominant color is now selected from visible pixels only; fully transparent pixels can no longer become the dominant color
- Color frequencies are now calculated against the visible-pixel count instead of the total pixel count, so palettes from images with transparency sum to 100%; a fully transparent image now returns an empty palette with no dominant color instead of reporting misleading frequencies
- Harmony colors are now rounded rather than truncated when converted back to RGB, removing a systematic -1 channel bias
- `hex_to_rgb` now validates its input with a clear `ValueError` for malformed strings and supports three-digit CSS shorthand such as `#fff`
- Removed the unreachable `k == 1` branch in `rgb_to_cmyk` (black is already special-cased)
- Tailwind config keys derived from filenames are now sanitized: spaces and other characters invalid in CSS/Tailwind identifiers are replaced with hyphens
- Quantized analysis (`--colors N`) now preserves the alpha channel: transparent pixels are no longer converted to opaque black before counting
- Fully transparent pixels no longer influence palette boundaries during quantization; their RGB payload is flattened to a single color before median cut runs
- Corrected the 1.1.0 changelog entry below: `get_flattened_data()` was added in Pillow 12.1.0, not Pillow 10
- `analyze_image` now catches `Image.DecompressionBombError` (not an `OSError` subclass): an image exceeding the pixel limit returns None and is skipped in batch processing instead of raising
- Removed the redundant `UnidentifiedImageError` catch (it is an `OSError` subclass)
- `rgb_to_hex`, `rgb_to_cmyk`, and `find_harmonies` now raise `ValueError` for channel values outside 0-255, matching the `hex_to_rgb` validation
- `max_colors` is validated up front: `analyze_image` raises `ValueError` and the CLI exits with a clear message for values outside 0-256, instead of failing inside quantization
- `batch_process` now processes files in sorted order and skips a file whose report cannot be saved instead of aborting the whole batch
- The wheel now ships the `py.typed` marker promised by the `Typing :: Typed` classifier
- Output filenames derived from source images are now collision-resistant: when sanitization alters a name, a stable digest suffix keeps distinct files from overwriting each other, and backslashes are replaced for cross-platform safety
- Filenames are sanitized before being embedded in generated reports and CSS/JS comments, so a crafted filename cannot inject content into output files
- Pixels sharing an RGB value but differing in alpha now aggregate into one palette entry instead of appearing as duplicate colors with split frequencies

### Changed

- Minimum Pillow version raised to 12.3.0, excluding versions affected by the PSD-loader out-of-bounds write (CVE-2026-25990) and later memory-safety advisories; `pip-audit` in CI guards against newer advisories
- Documented why the decompression-bomb limit retains the Pillow default of ~179 MP rather than tightening it
- CI now fails when test coverage drops below 90%
- GitHub Actions are pinned to commit SHAs, CI jobs run with least-privilege permissions and no persisted checkout credentials, and every push and pull request runs `pip-audit`
- The package version is now single-sourced in `pyproject.toml` and read at runtime via `importlib.metadata`
- `mypy` now runs clean on the package, and imports across the package and tests are isort-ordered

### Removed

- Python 3.9 support (end of life since October 2025); the minimum is now Python 3.10
- The deprecated `getdata()` fallback; Pillow >= 12.3.0 always provides `get_flattened_data()`

### Added

- SECURITY.md with a private vulnerability reporting channel
- Alpha-channel regression tests covering mixed transparent/opaque and fully transparent images
- CLI test suite (`tests/test_cli.py`) covering argument validation, output formats, batch mode, and exit codes
- Edge-case tests for hue/saturation/brightness sort orders, grayscale/palette/LA image modes, corrupt input files, oversized-image rejection, and the decompression-bomb guard

## [1.2.0] - 2026-04-28

### Added

- CSS / Design Token Export via `--format css` (CLI) and `output_format='css'` (API): three files are written per image
  - `{filename}_tokens.css` — CSS custom properties (`--color-1: #3a7bd5;`) with dominant-color property
  - `{filename}_tokens.json` — W3C Design Token Community Group format (`$type: "color"`) compatible with Style Dictionary and Figma Variables import
  - `{filename}_tailwind.js` — Tailwind CSS `colors` config snippet ready to paste into `tailwind.config.js`
- 11 new unit tests covering CSS, Design Token, and Tailwind output (including batch processing)

## [1.1.0]

### Added

- Color quantization support via `--colors N` CLI flag and `max_colors` parameter in `analyze_image` and `batch_process`; reduces images to a meaningful palette using median-cut before analysis
- JSON output format via `--format json` CLI flag and `output_format` parameter in `save_analysis` and `batch_process`
- 50 unit tests covering `ColorConverter`, `ColorHarmony`, `ImageAnalyzer`, `save_analysis`, and `batch_process`
- GitHub Actions CI workflow running tests and linting across Python 3.9–3.13

### Changed

- `batch_process` now mirrors the input subdirectory structure in the output directory (previously all outputs landed flat)
- Color harmonies are now computed only for the top 50 colors per image instead of every unique pixel color, significantly reducing processing time on large images
- `sort_by` parameter now raises `ValueError` immediately for unrecognised values instead of silently falling back to frequency sorting
- `save_analysis` raises `ValueError` for unrecognised `output_format` values
- Minimum supported Python version raised to 3.9

### Fixed

- `hex_to_rgb` now returns a correctly typed `Tuple[int, int, int]` instead of a variable-length generator tuple
- Image open errors now catch specific exceptions (`OSError`, `UnidentifiedImageError`) instead of a bare `except Exception`, preventing silent swallowing of unrelated errors
- Added `Image.MAX_IMAGE_PIXELS` guard to protect against decompression bomb attacks
- Pixel data read via `get_flattened_data()` (Pillow ≥ 12.1) with fallback to `getdata()`, resolving a deprecation warning

### Removed

- `color_analysis.py` legacy standalone script (superseded by the `color_analysis_tool` package)
- Placeholder `__email__` field from `__init__.py`

## [1.0.2]

### Added

- DOI badge and citation information in README (10.5281/zenodo.17848059)

## [1.0.1]

### Changed

- Removed unused `colormath` dependency (CMYK conversion uses built-in algorithm)
- Removed unused `os` import from the legacy standalone script
- Lighter package with fewer dependencies (only Pillow and tqdm required)

## [1.0.0]

### Added

- Initial stable release
- Comprehensive color analysis for images
- Multiple color space support (RGB, HEX, CMYK)
- Color harmony calculations:
  - Complementary colors (180° hue offset)
  - Analogous colors (±30° hue offset)
  - Triadic colors (120° hue spacing)
  - Tetradic colors (90° hue spacing)
- Multiple sorting options for colors:
  - By frequency (default)
  - By hue
  - By saturation
  - By brightness
- Dominant color detection
- Batch processing with recursive directory scanning
- Support for multiple image formats: PNG, JPG/JPEG, TIFF, WebP, and PSD
- Command-line interface (`color-analysis` command)
- Python API for library usage
- Progress bars for batch processing
- Detailed text reports with full color information
- MIT License
- CITATION.cff for academic citations
- Zenodo integration for DOI minting

### Changed

- Built with Python 3.7+ compatibility
- PEP 621 compliant packaging with `pyproject.toml`
- Type hints throughout the codebase

[Unreleased]: https://github.com/MichailSemoglou/color-analysis-tool/compare/v4.2.0...HEAD
[4.2.0]: https://github.com/MichailSemoglou/color-analysis-tool/compare/v4.1.0...v4.2.0
[4.1.0]: https://github.com/MichailSemoglou/color-analysis-tool/compare/v4.0.0...v4.1.0
[4.0.0]: https://github.com/MichailSemoglou/color-analysis-tool/compare/v3.4.0...v4.0.0
[3.4.0]: https://github.com/MichailSemoglou/color-analysis-tool/compare/v3.3.0...v3.4.0
[3.3.0]: https://github.com/MichailSemoglou/color-analysis-tool/compare/v3.2.0...v3.3.0
[3.2.0]: https://github.com/MichailSemoglou/color-analysis-tool/compare/v3.1.0...v3.2.0
[3.1.0]: https://github.com/MichailSemoglou/color-analysis-tool/compare/v3.0.1...v3.1.0
[3.0.1]: https://github.com/MichailSemoglou/color-analysis-tool/compare/v3.0.0...v3.0.1
[3.0.0]: https://github.com/MichailSemoglou/color-analysis-tool/compare/v2.0.1...v3.0.0
[2.0.1]: https://github.com/MichailSemoglou/color-analysis-tool/compare/v2.0.0...v2.0.1
[2.0.0]: https://github.com/MichailSemoglou/color-analysis-tool/compare/v1.4.0...v2.0.0
[1.4.0]: https://github.com/MichailSemoglou/color-analysis-tool/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/MichailSemoglou/color-analysis-tool/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/MichailSemoglou/color-analysis-tool/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/MichailSemoglou/color-analysis-tool/compare/v1.0.2...v1.1.0
[1.0.2]: https://github.com/MichailSemoglou/color-analysis-tool/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/MichailSemoglou/color-analysis-tool/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/MichailSemoglou/color-analysis-tool/releases/tag/v1.0.0
