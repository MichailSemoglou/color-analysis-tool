# Image Color Analysis Tool

[![CI](https://github.com/MichailSemoglou/color-analysis-tool/actions/workflows/ci.yml/badge.svg)](https://github.com/MichailSemoglou/color-analysis-tool/actions/workflows/ci.yml)
[![PyPI version](https://badge.fury.io/py/color-analysis-tool.svg)](https://badge.fury.io/py/color-analysis-tool)
[![PyPI Downloads](https://static.pepy.tech/personalized-badge/color-analysis-tool?period=total&units=INTERNATIONAL_SYSTEM&left_color=GREY&right_color=BLUE&left_text=downloads)](https://pepy.tech/projects/color-analysis-tool)
[![Concept DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.17848058.svg)](https://doi.org/10.5281/zenodo.17848058)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)

A command-line tool and Python library for color-managed palette extraction, perceptual color difference, and accessibility contrast. Palette extraction runs deterministic k-means++ in OKLab (Ottosson 2020). Near-duplicate merging and distance queries default to CIEDE2000 (Sharma, Wu, and Dalal 2005), and the library distance API also accepts CAM16-UCS (Li et al. 2017). Built for computational color research, it reports WCAG 2.2 contrast and experimental APCA Lc values, and `color-analysis --verify-sources` reruns the published reference checks.

v4.2.0 · released December 2026 · MIT

## Quickstart

```bash
pip install color-analysis-tool
color-analysis photo.jpg output/
```

## Statement of Need

Color is a primary analytical variable in digital humanities, computational aesthetics, design research, and cultural analytics, yet reproducible image color analysis often depends on fragmented toolchains. Browser-oriented palette libraries concentrate on RGB extraction, while Python color-science libraries supply conversions and appearance models without an image-level palette workflow. Practitioners therefore combine quantization scripts, ad hoc CMYK conversion, and separate contrast checks. Such pipelines are difficult to version, audit, and cite, and they seldom handle ICC input profiles, perceptual color difference, and provenance consistently.

The Image Color Analysis Tool addresses this gap with a documented, deterministic pipeline for color-managed analysis in one pip-installable library and CLI. Embedded or explicit ICC profiles are transformed to sRGB before analysis, with the source profile recorded in reports and token metadata. Palette extraction clusters in OKLab (Ottosson 2020) with deterministic k-means++ and near-duplicate merging by CIEDE2000 (Sharma, Wu, and Dalal 2005), with CAM16-UCS (Li et al. 2017) available through the library distance API under declared viewing conditions. The tool reports WCAG 2.2 contrast ratios against white, black, and the dominant color alongside experimental APCA Lc values, generates fixed-offset OkLCh hue-rotation harmony candidates with CSS Color 4 gamut mapping, and performs ICC-based CMYK conversion (FOGRA39 by default, custom profiles supported). Schema-versioned JSON records software version, profile provenance, the effective run configuration, and explicit limitations and assumptions. Design-token metadata records profile provenance, the effective run configuration, and the same limitations and assumptions. Plain-text reports, a pandas DataFrame API with provenance, limitations, and assumptions in `attrs`, and design-token exports (CSS custom properties, W3C Design Tokens, Tailwind CSS v4 `@theme`) support downstream research and design-system workflows. A researcher can process an image corpus in one batch command, cite the software through a persistent DOI, and rerun the published reference checks with `color-analysis --verify-sources`.

## Related projects

color-analysis-tool is a research instrument for computational color science. Designer workflows belong to [ChromaSpec](https://github.com/MichailSemoglou/chromaspec), the sister project for design teams. ChromaSpec provides palette extraction and analysis, theme suggestions, PDF swatch reports, and SVG input. Its features are reachable from Python, the command line, a web interface, a REST API, and the TypeScript client.

## Features

- **Perceptual Palette Extraction**: Deterministic k-means++ clustering in OKLab with coverage weights and near-duplicate merging at CIEDE2000 2.2; the library API also accepts `distance="cam16_ucs"`, and the v1 exact-counting pipeline remains available via `--extractor legacy`
- **Multiple Color Spaces**: Support for RGB, HEX, CMYK, OKLab, OkLCh, CIELAB, and CIE XYZ color formats
- **Fixed-Offset Color Harmony Candidates**: Complementary, analogous, triadic, and tetradic candidates from fixed hue offsets in OkLCh with CSS Color 4 gamut mapping, computed for the first 50 colors after sorting; the v1 HSV engine remains available via `--harmony-engine hsv_legacy`
- **Accessibility Report**: WCAG 2.2 normal-text contrast verdicts (AA 4.5:1, AAA 7.0:1) against white, black, and the dominant color, with scope and thresholds recorded in text, JSON, and token outputs and in DataFrame columns; large-text and non-text thresholds are not evaluated; experimental APCA Lc values carry an explicit status in tabular exports; the CSS custom-properties file carries the white and black ratios
- **Color-Managed Ingestion**: Embedded and explicit ICC input profiles transformed to sRGB before analysis, with FOGRA39 decoding for untagged CMYK images and profile provenance records in JSON, design-token, and DataFrame outputs
- **Alpha Policy and Compositing**: Explicit `visible` (default) and `composite` alpha policies; `visible` counts nonzero-alpha pixels with their raw RGB channels, while `--alpha-policy composite --background HEX` composites nonzero-alpha pixels over a declared background before palette weighting, WCAG contrast, and APCA contrast; fully transparent pixels are excluded in both policies
- **Recorded Run Configuration**: JSON, design-token metadata, and DataFrame `attrs` record the extractor, harmony engine, CMYK method, distance metric and CAM16 viewing conditions, palette size controls, seed, merge threshold, sample cap, auto-palette threshold, sort order, truncation, alpha policy, background, resource budgets, analysis truncation, and the warning-band opt-in `allow_large_images`
- **Declared Limitations and Assumptions**: JSON, design-token metadata, DataFrame `attrs`, and batch manifests carry shared `limitations` and policy-specific `assumptions` lists
- **On-Demand Source Verification**: `--verify-sources` reruns the published CIEDE2000, OKLab, WCAG 2.2, and APCA-W3 reference checks and reports the source versions used
- **ICC-Managed CMYK**: ICC-based conversion through the bundled FOGRA39 profile (ISO Coated v2); custom profiles via `--cmyk-profile`; the v1 formula remains as `device_naive`
- **Color Sorting Options**: `frequency` sorts by weight, `hue` by OkLCh hue, `saturation` by OkLCh chroma, and `brightness` by OkLCh lightness
- **Automatic Palette Sizing**: Bounded palettes out of the box: high-color images are reduced to 32 colors automatically; use `--colors N` for explicit control, or `--colors 0` to disable palette reduction, which enriches at most the 4096 most frequent colors before per-color work
- **Resource Budgets and Decoding Guardrails**: Per-run `max_pixels`, `max_memory_mb`, and cooperative `time_budget_seconds` bounds (CLI flags `--max-pixels`, `--max-memory-mb`, `--time-budget-seconds`); pixel and memory caps are checked after the header read and before decoding, WebP canvas dimensions from the RIFF header are checked before `Image.open` creates its decoder and allocates the canvas, Pillow’s `Image.MAX_IMAGE_PIXELS` is never modified, oversized images fail with a clear `ImageLimitError` message naming the effective limit and source, and images in Pillow’s warning band are rejected by default unless `--allow-large-images` (or `allow_large_images=True`) opts in up to twice Pillow’s default limit
- **Dominant Color Detection**: Automatically identify the most prominent color
- **Batch Processing**: Analyze multiple images recursively with structured per-file outcomes, failure reasons, optional fail-fast behavior, and a schema-versioned JSON run manifest
- **Flexible Output**: Generate reports as plain text, structured JSON, or design-ready CSS tokens; the Python API also returns a pandas DataFrame
- **Design Token Export**: Output CSS custom properties (HEX and OkLCh), W3C Design Tokens JSON, and Tailwind CSS v4 `@theme` with `--format css`
- **Format Support**: Works with PNG, JPG, TIFF, WebP, and PSD files
- **Progress Tracking**: Visual progress bars for processing status
- **CLI and API**: Use as a command-line tool or import as a Python library
- **Tested**: Unit tests covering converters, harmonies, clustering, accessibility, analysis, CLI, and all output formats

## Installation

### From PyPI (Recommended)

```bash
pip install color-analysis-tool
```

### Optional pandas extra

```bash
pip install "color-analysis-tool[pandas]"
```

The extra enables `output_format='dataframe'` on `save_analysis`. The base install keeps Pillow and tqdm as its only runtime dependencies.

### From Source

1. Clone the repository:

```bash
git clone https://github.com/MichailSemoglou/color-analysis-tool.git
cd color-analysis-tool
```

2. Create and activate a virtual environment (recommended):

```bash
python -m venv venv
source venv/bin/activate  # On Windows, use: venv\Scripts\activate
```

3. Install the package. This step is required because the `src/` layout does not expose the package directly from the checkout:

```bash
# For regular use
pip install .

# For development (editable install with dev dependencies)
pip install -e ".[dev]"
```

### Docker

The Dockerfile uses Python 3.13 and the resolved runtime versions in `requirements.lock`.

```bash
docker build -t color-analysis-tool:4.2.0 .
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD:/data" color-analysis-tool:4.2.0 /data/photo.jpg /data/output --format json
```

The mount makes the current directory available as `/data`; input and output paths in the command refer to that mount.

Pillow’s default pixel limit of 89,478,485 pixels (~89 MP) applies to every run: images above that default fail with a clear resource-limit error, including the warning band up to twice that limit (~179 MP), unless you pass `--allow-large-images` to accept warning-band images up to ~179 MP. Images above twice the default still fail, and the package never changes `Image.MAX_IMAGE_PIXELS`. Bound the container as well so a run cannot exhaust the host; for example:

```bash
docker run --rm --memory 1g --cpus 1 --user "$(id -u):$(id -g)" -v "$PWD:/data" color-analysis-tool:4.2.0 /data/photo.jpg /data/output --format json --max-memory-mb 128 --time-budget-seconds 60
```

Container memory limits cover the whole process, including the decoded RGBA image, Python, and Pillow buffers. `--max-memory-mb` caps the decoded image at four bytes per pixel (`max_memory_mb * 1024 * 1024 // 4` pixels), and `--max-pixels` caps width times height; when both are set, the smaller cap applies. Under `alpha_policy="composite"`, temporary full-size RGBA and alpha buffers raise peak memory to roughly three times the decoded image size, so memory budgets and container limits should allow that overhead. Unbounded analysis (`--colors 0`) enriches at most 4096 colors, file exports write at most 1000 colors, and DataFrame exports are not subject to the file-export cap and can contain up to 4096 colors. The `--memory 1g` and `--cpus 1` values are starting points; measure a representative corpus before reducing them.

## Usage

### Color-managed input

Embedded ICC profiles are transformed to the sRGB working space before pixel counting. Use `--input-profile PATH` or `input_profile=` to override an embedded profile or characterize an untagged scan. Untagged CMYK images use the bundled FOGRA39 profile; other untagged images are assumed to be sRGB. Alpha handling is selected with `alpha_policy`. The default `visible` policy excludes fully transparent pixels (alpha 0) from the palette and counts pixels with any nonzero alpha using their original RGB channels rather than blending them against a background. The opt-in `composite` policy composites pixels with nonzero alpha over the declared `background` color before palette weighting, WCAG contrast, and APCA contrast; fully transparent pixels remain excluded. On the CLI, use `--alpha-policy composite --background "#ffffff"`; with the Python API, pass `alpha_policy="composite", background="#ffffff"`. The background accepts a 3- or 6-digit hex color with an optional leading `#` and is recorded as lowercase `#rrggbb`. The `composite` policy requires a background, and the `visible` policy rejects one. JSON and design-token metadata record the source profile as a provenance record with display name, source (`embedded`, `explicit`, or `assumed`), and SHA-256 for file-based profiles; they also record `alpha_policy` and `background` in the run configuration. Text and CSS reports carry the display name, source, and alpha policy, text reports include a compact run configuration summary, and DataFrame exports attach the same provenance under `DataFrame.attrs`.

### Resource budgets and decoding guardrails

Expensive analysis is bounded before per-color work. With `max_colors=0` (`--colors 0`), the legacy and perceptual extractors keep at most 4096 unique visible colors, ranked by frequency with ties broken by ascending RGB tuple, before per-color CMYK, OkLCh, contrast, and harmony computation. `ANALYSIS_COLOR_LIMIT` in `color_analysis_tool.analyzer` records that cap. Weights remain percentages of all visible pixels, so omitted colors leave the weights summing below 100. When the cap applies, `run_configuration.analysis_truncation` records `{"limit": 4096, "original_count": N}`. File exports truncate output to 1000 colors when an analysis yields more; DataFrame exports are not subject to the file-export cap and can contain up to 4096 colors. Direct calls to `extract_palette` bound `k` at `MAX_K` (256) and raise `ValueError` above it.

`max_pixels`, `max_memory_mb`, `time_budget_seconds`, and `allow_large_images` are accepted by `analyze_image` and `batch_process` and by the CLI as `--max-pixels`, `--max-memory-mb`, `--time-budget-seconds`, and `--allow-large-images`. `max_pixels` is a positive integer cap on width times height. `max_memory_mb` is a positive integer budget for the decoded RGBA image at four bytes per pixel, which gives a pixel cap of `max_memory_mb * 1024 * 1024 // 4`; when both caps are set, the smaller one applies. Under `alpha_policy="composite"`, temporary full-size RGBA and alpha buffers can raise peak memory to roughly three times the decoded image size. Pixel counts at the effective limit pass, and larger images fail before decoding. WebP canvas dimensions are parsed from the RIFF header and checked against the effective limit before `Image.open` creates the decoder and allocates the canvas. The effective pixel limit is the smallest of the explicit budgets and Pillow’s ceiling: `Image.MAX_IMAGE_PIXELS` by default, twice that value when `allow_large_images` is true, or no Pillow ceiling when `Image.MAX_IMAGE_PIXELS` is `None`. The failure is an `ImageLimitError` (subclass of `OSError`) naming the actual pixel count, effective limit, source of the limit, and a next step; raw Pillow wording is not shown. `time_budget_seconds` is a positive finite number of seconds per image. The deadline starts before the image is opened and is cooperative: it is checked at phase boundaries after open and convert, after visible-color counting, before and after clustering, and before, during, and after per-color enrichment, while image decoding and a single counting or clustering pass cannot be interrupted mid-step.

An `ImageLimitError`, corrupt-input error, or time-budget failure returns `None` from `analyze_image` after logging the error; with `_raise_errors=True` the error is raised instead. Batch processing records a failed outcome whose `reason` includes the clear message and continues with the remaining files, and the CLI exits with status 1. The package never modifies `Image.MAX_IMAGE_PIXELS`. By default, images above Pillow’s default pixel limit fail even in the warning band; pass `--allow-large-images` or `allow_large_images=True` to accept warning-band images up to twice Pillow’s default limit (~179 MP), while images above twice the default still fail and explicit budgets still apply. To suppress Pillow’s warning during the brief lazy header read (`Image.open`), the package serializes that header read with a module lock and temporarily ignores `Image.DecompressionBombWarning` process-wide for that window. Pillow rechecks its global pixel limit while decoding some formats (TIFF, GIF seek paths, and MPO); when `--allow-large-images` or `allow_large_images=True` permits a warning-band image, the package serializes that decode under the same lock and warning suppression and restores the filter afterward, so the documented contract holds for those formats too. Decoding and conversion for all other images run outside the lock and warning window, and `Image.MAX_IMAGE_PIXELS` is never changed.

### Command Line Interface

After installation, you can use the `color-analysis` command:

```bash
# Show all available options
color-analysis --help

# Analyze a single image
color-analysis path/to/image.jpg output/directory

# Process all images in a directory
color-analysis path/to/image/directory output/directory

# Stop after the first failed image and mark remaining supported images as skipped
color-analysis path/to/image/directory output/directory --fail-fast

# Enable verbose logging
color-analysis path/to/image.jpg output/directory -v

# Sort colors by different criteria
color-analysis path/to/image.jpg output/directory -s hue
color-analysis path/to/image.jpg output/directory -s saturation
color-analysis path/to/image.jpg output/directory -s brightness

# Reduce to 32 colors (default is 'auto': an automatic bounded
# palette; -c 0 disables palette reduction and enriches at most
# the 4096 most frequent colors)
color-analysis path/to/image.jpg output/directory -c 32

# Output as JSON instead of plain text
color-analysis path/to/image.jpg output/directory -f json

# Export design tokens (CSS custom properties, W3C Design Tokens, Tailwind v4 @theme)
color-analysis path/to/image.jpg output/directory -f css

# Reproduce v1 results (exact counting, HSV harmonies, naive CMYK)
color-analysis path/to/image.jpg output/directory --extractor legacy --harmony-engine hsv_legacy --cmyk-method device_naive

# Combine options
color-analysis path/to/image/directory output/directory -c 64 -s hue -f json -v
color-analysis path/to/image/directory output/directory -c 32 -f css

# Override the embedded input profile or characterize an untagged scan
color-analysis scan.tiff output/directory --input-profile path/to/source.icc

# Composite nonzero-alpha pixels over a declared background before analysis
color-analysis logo.png output/directory --alpha-policy composite --background "#ffffff"

# Bound image pixels and decoded memory for this run
color-analysis path/to/image.jpg output/directory --max-pixels 1000000 --max-memory-mb 64

# Apply a cooperative wall-clock budget checked at analysis phase boundaries
color-analysis path/to/image.jpg output/directory --time-budget-seconds 30

# Allow images in Pillow's warning band up to twice its default pixel limit
color-analysis path/to/image.jpg output/directory --allow-large-images

# Rerun the published reference checks and report the source versions used
color-analysis --verify-sources

# Show version
color-analysis --version
```

### Python API

You can also use the tool as a library in your Python projects:

```python
from color_analysis_tool import ImageAnalyzer

analyzer = ImageAnalyzer()

# Analyze a single image with custom sorting
hue_info = analyzer.analyze_image("path/to/image.jpg", sort_by="hue")

# Reduce to 32 colors before analysis (recommended for photos)
photo_info = analyzer.analyze_image("path/to/photo.jpg", max_colors=32)

# Override the embedded input profile or characterize an untagged scan
scan_info = analyzer.analyze_image("scan.tiff", input_profile="path/to/source.icc")

# Composite nonzero-alpha pixels over a declared background before analysis
logo_info = analyzer.analyze_image("logo.png", alpha_policy="composite", background="#ffffff")

# Bound image pixels, decoded memory, and wall-clock time for one analysis
bounded_info = analyzer.analyze_image(
    "photo.jpg", max_pixels=1_000_000, max_memory_mb=64, time_budget_seconds=30
)

# Allow images in Pillow's warning band up to twice its default pixel limit
large_info = analyzer.analyze_image("photo.jpg", allow_large_images=True)

# Save as plain text (default); the stored sort_by is recorded automatically
analyzer.save_analysis("output/directory", hue_info)

# Override the recorded sort order explicitly
analyzer.save_analysis("output/directory", photo_info, sort_by="brightness")

# Save as JSON
analyzer.save_analysis("output/directory", photo_info, output_format="json")

# Export design tokens (writes _tokens.css, _tokens.json, _tailwind.css)
analyzer.save_analysis("output/directory", scan_info, output_format="css")

# Process multiple images recursively; returns a BatchResult summary
result = analyzer.batch_process("input/directory", "output/directory", sort_by="frequency")
print(
    f"Wrote {result.succeeded} of {result.total} reports; failed: {result.failed}; skipped: {result.skipped}"
)
print(f"Manifest: {result.manifest_path}")

# Batch with palette reduction and JSON output
analyzer.batch_process("input/directory", "output/directory", max_colors=64, output_format="json")

# Batch with design token export
analyzer.batch_process("input/directory", "output/directory", max_colors=32, output_format="css")
```

#### DataFrame output

With the optional `pandas` extra installed, `output_format='dataframe'` returns a `pd.DataFrame` and writes no files. Each row is one palette color, and the table has 38 columns: `hex` and `weight` alongside `rgb_*`, `cmyk_*`, `oklab_*`, `oklch_*`, `lab_*`, `xyz_*`, `wcag_*`, and `apca_*` groups, followed by `alpha_policy` and `background` columns that record the effective alpha handling for every row. The WCAG group starts with `wcag_scope` (`normal_text`), `wcag_aa_threshold` (4.5), and `wcag_aaa_threshold` (7.0), followed by per-background columns such as `wcag_on_white_ratio`, `wcag_on_black_aa`, and `wcag_vs_dominant_aaa`; the contrast background is identified by the column name. The APCA group contains `apca_status` (`experimental`), `apca_on_white`, and `apca_on_black`. The `wcag_vs_dominant_*` columns are null for the dominant color itself and when a color has no contrast report, and every WCAG and APCA column is null when contrast is absent.

`DataFrame.attrs` carries the analysis provenance: `schema_version`, `software_version`, `filename`, `dimensions`, `format`, `dominant_color`, `input_profile`, `cmyk_profile`, `run_configuration`, `limitations`, and `assumptions`. The profile, configuration, limitation, and assumption records use the same shape as JSON output. pandas does not preserve `attrs` across all operations, so copy them explicitly when transforming a table.

```python
palette_df = analyzer.save_analysis("output/directory", photo_info, output_format="dataframe")
print(palette_df[["hex", "weight", "oklch_l", "oklch_c", "oklch_h", "lab_l", "xyz_y"]])
print(palette_df.attrs["input_profile"])
print(palette_df.attrs["run_configuration"]["distance_metric"])
```

Harmonies are variable-length lists and remain on `ColorInfo.harmonies` rather than the tabular schema. `batch_process` accepts the file-based formats only (`txt`, `json`, and `css`). It validates its options and the input directory before processing, then continues past per-file failures by default. `BatchResult` carries `total`, `succeeded`, `failed`, and `skipped` counts plus an `outcomes` record for every supported input. Each outcome contains a path, a status (`succeeded`, `failed`, or `skipped`), and a failure reason or skip cause. The `failed` field remains a tuple of failed paths. Unsupported files are excluded from the batch input list.

Empty batches, batches with per-file failures, and interrupted batches write `batch-manifest.json` in the output directory. Invalid options, invalid input directories, and invalid explicit input profiles abort without writing a manifest. The manifest records the tool version, effective options (including `alpha_policy`, `background`, `max_pixels`, `max_memory_mb`, `time_budget_seconds`, and `allow_large_images`), shared `limitations`, policy-specific `assumptions`, relative input paths, summary counts, and per-input outcomes. Each successful outcome also lists every output’s relative path and SHA-256 checksum, allowing output bytes to be verified after a batch. Its packaged Draft 2020-12 schema is `color_analysis_tool/schemas/batch-manifest-v1.json`; the `alpha_policy`, `background`, `max_pixels`, `max_memory_mb`, `time_budget_seconds`, and `allow_large_images` option properties are optional additive fields. Pass `fail_fast=True` or `--fail-fast` to stop after the first failure; remaining supported inputs count as skipped, so `total = succeeded + len(failed) + skipped`. An interrupt marks uncompleted inputs as skipped before the CLI exits with status 130. Any batch failure, or a batch with no supported images, exits with status 1.

Multi-file token exports roll back as a bundle when any replacement fails. Newly created files are removed, while overwritten files are restored with their original bytes and permissions. This applies to the CSS custom-properties, W3C Design Token, and Tailwind files produced by `output_format='css'`.

#### Working with Analysis Results

```python
from color_analysis_tool import ImageAnalyzer, ColorConverter, ColorHarmony

analyzer = ImageAnalyzer()
image_info = analyzer.analyze_image("photo.jpg")

# Access image metadata
print(f"Image: {image_info.filename}")
print(f"Dimensions: {image_info.dimensions}")
print(f"Dominant color: {image_info.dominant_color}")

# Iterate through colors
for color in image_info.colors[:10]:  # Top 10 colors
    print(f"RGB: {color.rgb}, HEX: {color.hex}, Weight: {color.weight}%")
    print(f"  OkLCh: {color.oklch}, WCAG on white: {color.contrast.on_white.wcag_ratio}")
    print(f"  Complementary: {color.harmonies['complementary']}")

# Use utility classes directly (static methods - no instantiation needed)
cmyk = ColorConverter.rgb_to_cmyk(255, 128, 64)  # ICC, FOGRA39
oklab = ColorConverter.rgb_to_oklab((255, 128, 64))
oklch = ColorConverter.rgb_to_oklch((255, 128, 64))
lab = ColorConverter.rgb_to_lab((255, 128, 64))  # CIELAB, D65
xyz = ColorConverter.rgb_to_xyz((255, 128, 64))  # CIE XYZ, D65, Y normalized to 1
harmonies = ColorHarmony.find_harmonies((255, 128, 64))

# Compare colors with CIEDE2000 (default) or CAM16-UCS under declared viewing conditions
from color_analysis_tool.color_spaces import color_distance, rgb_to_cam16_ucs
from color_analysis_tool.extractors.clustering import extract_palette

ciede2000 = color_distance((0, 255, 0), (0, 247, 0))
cam16_ucs = color_distance((0, 255, 0), (0, 247, 0), distance="cam16_ucs")
coords = rgb_to_cam16_ucs((42, 157, 143))  # sRGB viewing preset

# Merge near-duplicate clusters with CAM16-UCS instead of CIEDE2000
counts = {(0, 255, 0): 100, (0, 247, 0): 100, (0, 0, 255): 1, (255, 0, 0): 1, (0, 255, 255): 1}
clusters = extract_palette(counts, k=4, distance="cam16_ucs")
```

### Example Output

The tool generates a detailed analysis file for each image with the following information:

- Image metadata (dimensions, format, input profile)
- Dominant color information
- Palette weights with sorting options
- RGB, HEX, CMYK (FOGRA39), and OkLCh values for each significant color
- WCAG 2.2 normal-text contrast verdicts (AA 4.5:1, AAA 7.0:1, with scope and threshold context) against white, black, and the dominant color, plus experimental APCA Lc values with an explicit status in tabular outputs
- Fixed-offset harmony candidates for the first 50 sorted colors, labeled by engine
- Design tokens (CSS, W3C, Tailwind v4) when using `--format css`
- Profile provenance records, the effective run configuration (including resource budgets, analysis truncation, and the `allow_large_images` opt-in), limitations, and assumptions in JSON, design-token metadata, DataFrame `attrs`, and batch manifests, with profile source labels in text and CSS and a compact run configuration summary in text reports
- A pandas DataFrame with 38 flattened palette, WCAG, APCA, and alpha-policy columns plus provenance, limitations, and assumptions in `DataFrame.attrs` when using `output_format='dataframe'` from the Python API

**Plain text output** (`-f txt`, default):

```text
Image Analysis for example.png
Dimensions: 100x100
Format: PNG
Input Profile: sRGB [assumed]
Run Configuration: extractor=perceptual, harmony_engine=oklch, cmyk_method=icc, distance_metric=ciede2000, alpha_policy=visible, background=none, max_colors=auto, k=none, seed=0, truncation=none, max_pixels=none, max_memory_mb=none, time_budget_seconds=none, analysis_truncation=none, allow_large_images=False
Dominant Color: RGB(42, 157, 143)

Colors (sorted by frequency):

Color #1:
  RGB: (42, 157, 143)
  HEX: #2a9d8f
  CMYK (FOGRA39 (ISO Coated v2) [assumed]): (79, 10, 49, 15)
  OkLCh: oklch(0.6304 0.1013 183.0314)
  Weight: 25.0%
  Contrast on white (normal text; AA threshold 4.5:1, AAA threshold 7.0:1): 3.32:1 (AA: no, AAA: no)
  Contrast on black (normal text; AA threshold 4.5:1, AAA threshold 7.0:1): 6.32:1 (AA: yes, AAA: no)
  APCA Lc (experimental): on white 60.3, on black -41.4

  Harmony Candidates (fixed-offset OkLCh hue rotation):
    Complementary:
      RGB(188, 110, 131)
    Analogous:
      RGB(85, 155, 108)
      RGB(42, 157, 143)
      RGB(38, 153, 174)
    Triadic:
      RGB(150, 122, 188)
      RGB(42, 157, 143)
      RGB(180, 123, 68)
    Tetradic:
      RGB(42, 157, 143)
      RGB(117, 133, 199)
      RGB(188, 110, 131)
      RGB(158, 136, 57)

Color #2:
  ...
```

**JSON output** (`-f json`; only the first of the four palette entries is shown). Each document records its schema version, software version, profile provenance records, effective run configuration (including `alpha_policy`, `background`, resource budgets, `analysis_truncation`, and `allow_large_images`), limitations, and assumptions. The packaged Draft 2020-12 schema is `color_analysis_tool/schemas/analysis-v2.json`; `alpha_policy`, `background`, `max_pixels`, `max_memory_mb`, `time_budget_seconds`, `analysis_truncation`, and `allow_large_images` are optional additive properties in that schema, `analysis-v1.json` is retained unchanged for legacy documents, and [MIGRATION.md](MIGRATION.md) describes the 1.0 to 2.0 changes and additive fields.

```json
{
  "schema_version": "2.0",
  "software_version": "4.2.0",
  "filename": "example.png",
  "dimensions": { "width": 100, "height": 100 },
  "format": "PNG",
  "input_profile": {
    "display_name": "sRGB",
    "source": "assumed",
    "sha256": null
  },
  "cmyk_profile": {
    "display_name": "FOGRA39 (ISO Coated v2)",
    "source": "assumed",
    "sha256": "128dc02f7246cc3807af0323695379f64151a8f27a587736acc59f8b6ce894b8"
  },
  "run_configuration": {
    "extractor": "perceptual",
    "harmony_engine": "oklch",
    "cmyk_method": "icc",
    "distance_metric": "ciede2000",
    "cam16_viewing_conditions": {
      "xyz_white": [95.047, 100.0, 108.883],
      "l_adapting": 4.074366543152521,
      "y_background": 20.0,
      "surround": { "f": 1.0, "c": 0.69, "n_c": 1.0 },
      "discount_illuminant": true
    },
    "max_colors": "auto",
    "k": null,
    "seed": 0,
    "merge_delta_e": 2.2,
    "sample_cap": 4096,
    "auto_palette_threshold": 256,
    "auto_palette_size": 32,
    "sort_order": "frequency",
    "truncation": null,
    "alpha_policy": "visible",
    "background": null,
    "max_pixels": null,
    "max_memory_mb": null,
    "time_budget_seconds": null,
    "analysis_truncation": null,
    "allow_large_images": false
  },
  "limitations": [
    "WCAG verdicts cover normal text only: AA at 4.5:1 or above and AAA at 7.0:1 or above. Large-text thresholds (AA 3.0:1, AAA 4.5:1) and the non-text threshold (3.0:1) are not evaluated.",
    "Contrast ratios cover white, black, and the dominant color only. Gradients, background images, and surrounding context are not evaluated.",
    "Harmony candidates are computed only for the first 50 colors after sorting. Later colors carry no harmonies.",
    "Unbounded analysis (max_colors=0) enriches at most 4096 colors when an image has more unique visible colors, keeping the most frequent; weights remain percentages of all visible pixels. File exports truncate output to 1000 colors when an analysis yields more. DataFrame exports are not subject to the file-export cap and can contain up to 4096 colors.",
    "APCA Lc values follow APCA-W3 0.0.98G-4g and are experimental. They are not a WCAG conformance criterion."
  ],
  "assumptions": [
    "Untagged non-CMYK images are assumed to be sRGB, and untagged CMYK images use the bundled FOGRA39 profile. Embedded or explicit profiles are converted to sRGB.",
    "Fully transparent pixels are excluded. Pixels with any nonzero alpha count with their original RGB channels rather than being composited against a background.",
    "Palette weights are percentages of visible pixels. Perceptual extraction uses deterministic k-means++ clustering in OKLab with CIEDE2000 near-duplicate merging.",
    "Harmony candidates use fixed hue offsets in OkLCh, or the v1 HSV engine when selected. They are starting points, not perceptual harmony guarantees.",
    "WCAG ratios assume opaque sRGB colors. The dominant color is not compared against itself."
  ],
  "dominant_color": [42, 157, 143],
  "colors": [
    {
      "rgb": [42, 157, 143],
      "hex": "#2a9d8f",
      "cmyk": [79, 10, 49, 15],
      "weight": 25.0,
      "oklch": [0.6304, 0.1013, 183.0314],
      "wcag": {
        "on_white": {
          "ratio": 3.32,
          "background": "white",
          "scope": "normal_text",
          "thresholds": { "aa": 4.5, "aaa": 7.0 },
          "aa": false,
          "aaa": false
        },
        "on_black": {
          "ratio": 6.32,
          "background": "black",
          "scope": "normal_text",
          "thresholds": { "aa": 4.5, "aaa": 7.0 },
          "aa": true,
          "aaa": false
        },
        "vs_dominant": null
      },
      "apca": { "status": "experimental", "on_white": 60.3, "on_black": -41.4 },
      "harmonies": {
        "complementary": [[188, 110, 131]],
        "analogous": [
          [85, 155, 108],
          [42, 157, 143],
          [38, 153, 174]
        ],
        "triadic": [
          [150, 122, 188],
          [42, 157, 143],
          [180, 123, 68]
        ],
        "tetradic": [
          [42, 157, 143],
          [117, 133, 199],
          [188, 110, 131],
          [158, 136, 57]
        ]
      }
    }
  ]
}
```

**CSS / Design Token output** (`-f css`): three files per image:

`example.png_tokens.css`

```css
/* Color palette extracted from example.png by Image Color Analysis Tool */
/* 4 colors, sorted by frequency */
/* Input profile: sRGB */
/* Alpha policy: visible (raw RGB for nonzero alpha); background: none */
/* WCAG ratios: normal text scope vs white/black (AA 4.5:1, AAA 7.0:1); large text and non-text not evaluated */
:root {
  --color-1: #2a9d8f; /* RGB(42, 157, 143) | 25.0% */
  --color-1-oklch: oklch(0.6304 0.1013 183.0314);
  --color-1-contrast-on-white: 3.32;
  --color-1-contrast-on-black: 6.32;
  --color-2: #3a7bd5; /* RGB(58, 123, 213) | 25.0% */
  --color-2-oklch: oklch(0.5862 0.1533 257.2335);
  --color-2-contrast-on-white: 4.22;
  --color-2-contrast-on-black: 4.97;
  --color-dominant: #2a9d8f;
  --color-dominant-oklch: oklch(0.6304 0.1013 183.0314);
}
```

(The example palette has four colors; entries 3 and 4 follow the same pattern.)

`example.png_tokens.json` (W3C Design Token format, compatible with Figma Variables and Style Dictionary; only the first token is shown)

```json
{
  "$schema": "https://design-tokens.github.io/community-group/format/",
  "$metadata": {
    "source": "example.png",
    "input_profile": {
      "display_name": "sRGB",
      "source": "assumed",
      "sha256": null
    },
    "cmyk_profile": {
      "display_name": "FOGRA39 (ISO Coated v2)",
      "source": "assumed",
      "sha256": "128dc02f7246cc3807af0323695379f64151a8f27a587736acc59f8b6ce894b8"
    },
    "run_configuration": {
      "extractor": "perceptual",
      "harmony_engine": "oklch",
      "cmyk_method": "icc",
      "distance_metric": "ciede2000",
      "cam16_viewing_conditions": {
        "xyz_white": [95.047, 100.0, 108.883],
        "l_adapting": 4.074366543152521,
        "y_background": 20.0,
        "surround": { "f": 1.0, "c": 0.69, "n_c": 1.0 },
        "discount_illuminant": true
      },
      "max_colors": "auto",
      "k": null,
      "seed": 0,
      "merge_delta_e": 2.2,
      "sample_cap": 4096,
      "auto_palette_threshold": 256,
      "auto_palette_size": 32,
      "sort_order": "frequency",
      "truncation": null,
      "alpha_policy": "visible",
      "background": null,
      "max_pixels": null,
      "max_memory_mb": null,
      "time_budget_seconds": null,
      "analysis_truncation": null,
      "allow_large_images": false
    },
    "limitations": [
      "WCAG verdicts cover normal text only: AA at 4.5:1 or above and AAA at 7.0:1 or above. Large-text thresholds (AA 3.0:1, AAA 4.5:1) and the non-text threshold (3.0:1) are not evaluated.",
      "Contrast ratios cover white, black, and the dominant color only. Gradients, background images, and surrounding context are not evaluated.",
      "Harmony candidates are computed only for the first 50 colors after sorting. Later colors carry no harmonies.",
      "Unbounded analysis (max_colors=0) enriches at most 4096 colors when an image has more unique visible colors, keeping the most frequent; weights remain percentages of all visible pixels. File exports truncate output to 1000 colors when an analysis yields more. DataFrame exports are not subject to the file-export cap and can contain up to 4096 colors.",
      "APCA Lc values follow APCA-W3 0.0.98G-4g and are experimental. They are not a WCAG conformance criterion."
    ],
    "assumptions": [
      "Untagged non-CMYK images are assumed to be sRGB, and untagged CMYK images use the bundled FOGRA39 profile. Embedded or explicit profiles are converted to sRGB.",
      "Fully transparent pixels are excluded. Pixels with any nonzero alpha count with their original RGB channels rather than being composited against a background.",
      "Palette weights are percentages of visible pixels. Perceptual extraction uses deterministic k-means++ clustering in OKLab with CIEDE2000 near-duplicate merging.",
      "Harmony candidates use fixed hue offsets in OkLCh, or the v1 HSV engine when selected. They are starting points, not perceptual harmony guarantees.",
      "WCAG ratios assume opaque sRGB colors. The dominant color is not compared against itself."
    ]
  },
  "palette": {
    "color-1": {
      "$type": "color",
      "$value": "#2a9d8f",
      "$description": "RGB(42, 157, 143) | 25.0% of image",
      "$extensions": {
        "com.color-analysis-tool": {
          "oklch": "oklch(0.6304 0.1013 183.0314)",
          "wcag": {
            "on_white": {
              "ratio": 3.32,
              "background": "white",
              "scope": "normal_text",
              "thresholds": { "aa": 4.5, "aaa": 7.0 },
              "aa": false,
              "aaa": false
            },
            "on_black": {
              "ratio": 6.32,
              "background": "black",
              "scope": "normal_text",
              "thresholds": { "aa": 4.5, "aaa": 7.0 },
              "aa": true,
              "aaa": false
            },
            "vs_dominant": null
          },
          "apca": {
            "status": "experimental",
            "on_white": 60.3,
            "on_black": -41.4
          }
        }
      }
    }
  }
}
```

`example.png_tailwind.css` (Tailwind CSS v4 `@theme`)

```css
/* Tailwind CSS v4 palette - extracted from example.png */
/* Import after your tailwindcss import: @import "./example.png_tailwind.css"; */
/* Input profile: sRGB */
/* Alpha policy: visible (raw RGB for nonzero alpha); background: none */
@theme {
  --color-example-png-1: oklch(0.6304 0.1013 183.0314); /* 25.0% */
  --color-example-png-2: oklch(0.5862 0.1533 257.2335); /* 25.0% */
  --color-example-png-3: oklch(0.6122 0.2082 22.241); /* 25.0% */
  --color-example-png-4: oklch(1 0 0); /* 25.0% */
  --color-example-png-dominant: oklch(0.6304 0.1013 183.0314);
}
```

## Requirements

- Python 3.11 or higher (tested on 3.11 through 3.14)
- Pillow >= 13.0.0 (with LittleCMS support for ICC conversion, bundled in the official wheels)
- tqdm >= 4.65.0
- pandas >= 2.0.0 (optional, for DataFrame output; install with `color-analysis-tool[pandas]`)

## Contributing

Contributions are welcome, including feature suggestions, bug reports, test cases, and documentation corrections. See [CONTRIBUTING.md](CONTRIBUTING.md) for suggestion guidelines, development setup, documentation conventions, and the pull request process.

## Citation

If you use this software in your research, please cite it using the metadata in [CITATION.cff](CITATION.cff). Use the [v4.2.0 DOI](https://doi.org/10.5281/zenodo.25738718) for version 4.2.0; the [concept DOI](https://doi.org/10.5281/zenodo.17848058) links to all versions. The previous-version relation in `.zenodo.json` refers to the [v4.1.0 DOI](https://doi.org/10.5281/zenodo.25454412). The algorithmic sources cited throughout the codebase are listed in [REFERENCES.md](REFERENCES.md).

### BibTeX

```bibtex
@software{semoglou_color_analysis_tool,
  author       = {Semoglou, Michail},
  title        = {Color Analysis Tool},
  version      = {4.2.0},
  year         = {2026},
  url          = {https://github.com/MichailSemoglou/color-analysis-tool},
  doi          = {10.5281/zenodo.25738718}
}
```

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## Acknowledgments

- [Pillow](https://python-pillow.org/) for image processing capabilities
- [tqdm](https://github.com/tqdm/tqdm) for progress bar functionality
- The [European Color Initiative](https://www.eci.org/) for the ISO Coated v2 (ECI) ICC profile bundled under `color_analysis_tool/profiles/`

## Changelog

See [CHANGELOG.md](CHANGELOG.md) for a history of changes to this project.

Upgrading from v1? See [MIGRATION.md](MIGRATION.md) for the v2 breaking changes and how to keep the v1 behavior.
