# Migration Guides

## Additive fields in analysis schema 2.0 and manifest schema 1.0

The analysis schema version remains `2.0` and the batch manifest schema version
remains `1.0`. New `limitations` and `assumptions` arrays, WCAG `background`,
`scope`, and `thresholds` fields, `alpha_policy` and `background`
run-configuration and manifest-option fields (the normalized `#rrggbb`
compositing background or null), `max_pixels`, `max_memory_mb`, and
`time_budget_seconds` run-configuration and manifest-option fields (positive
integer or null, and positive finite number or null), `allow_large_images`
run-configuration and manifest-option fields (boolean), `analysis_truncation` in
the analysis run configuration (a `truncation`-shaped record or null), and the
added DataFrame columns (including `alpha_policy` and `background`, bringing
the table to 38 columns) are additive. The new schema properties are optional,
so existing 2.0 analysis documents and 1.0 manifests continue to validate.
Current outputs emit `alpha_policy`, `background`, the three budget options,
`allow_large_images`, and `analysis_truncation` in every analysis document and
`alpha_policy`, `background`, the three budget options, and `allow_large_images`
in every batch manifest; consumers of older 2.0 or 1.0 documents should treat
them as optional.

If your code pins a copy of an earlier `analysis-v2.json` or
`batch-manifest-v1.json` schema, refresh that copy from the packaged schemas
before validating new output. The earlier schema files set
`additionalProperties: false`, so they reject the new optional fields,
including `alpha_policy`, `background`, the budget options, `allow_large_images`,
and `analysis_truncation`. Existing documents remain valid against the updated
schemas.

### Resource-limit and time-budget behavior

Images above Pillow’s default `Image.MAX_IMAGE_PIXELS` (89,478,485 pixels,
~89 MP) fail by default, including the warning band up to twice that limit.
Pass `--allow-large-images` or `allow_large_images=True` to accept
warning-band images up to twice the default; images above twice the default
still fail, and explicit `--max-pixels` and `--max-memory-mb` budgets still
apply. The package never modifies `Image.MAX_IMAGE_PIXELS`: it checks the lazy
header’s pixel count before decoding and translates Pillow’s hard-threshold
error into the exported `ImageLimitError` (a subclass of `OSError`) with a
clear message. With `_raise_errors=True`, `analyze_image` raises
`ImageLimitError`; otherwise it logs the error and returns `None`.

`time_budget_seconds` is cooperative and checked at phase boundaries (after
open and convert, after visible-color counting, before and after clustering,
and before, during, and after color enrichment); a single decode, counting, or
clustering pass is not interrupted mid-step.

## Analysis JSON schema 1.0 to 2.0

Analysis JSON documents now report `schema_version: "2.0"` and validate
against the packaged `color_analysis_tool/schemas/analysis-v2.json` schema.
The 1.0 schema remains at `color_analysis_tool/schemas/analysis-v1.json`
unchanged, so archived 1.0 documents keep validating against it. Dispatch
on `schema_version` and pick the matching schema file:

```python
import json
from importlib import resources

import jsonschema

SCHEMAS = {"1.0": "analysis-v1.json", "2.0": "analysis-v2.json"}
schema = json.loads(
    resources.files("color_analysis_tool")
    .joinpath("schemas", SCHEMAS[document["schema_version"]])
    .read_text(encoding="utf-8")
)
jsonschema.validate(document, schema)
```

### Profile fields are provenance records

`input_profile` and `cmyk_profile` changed from strings to objects:

```json
{
  "display_name": "FOGRA39 (ISO Coated v2)",
  "source": "assumed",
  "sha256": "128dc02f7246cc3807af0323695379f64151a8f27a587736acc59f8b6ce894b8"
}
```

`display_name` is the human-readable profile or method label: the built-in
label for untagged inputs and the bundled CMYK profile, the embedded
profile name, or the profile basename for custom profile files. `source`
is `"embedded"`, `"explicit"`, or `"assumed"`. `sha256` is the lowercase
SHA-256 digest of the profile bytes when a profile file backs the
conversion, including the bundled FOGRA39 profile even when its source is
`"assumed"`. It is `null` for the assumed sRGB working space and for
formula-only conversions such as `device_naive`.

A 1.0 document records only the display string. It does not record whether
a profile was embedded, supplied explicitly, or assumed, nor its bytes, so
those values cannot be recovered reliably. Keep 1.0 documents under the
1.0 schema and re-analyze the source image to obtain complete 2.0
provenance.

The Python API changes in the same way: `ImageInfo.input_profile` and
`ImageInfo.cmyk_profile` are `ProfileRecord` objects rather than strings,
and `convert_image_to_srgb` returns a `ProfileRecord` as its second value.
Use `record.display_name` for the previous label; `record.source` and
`record.sha256` provide the provenance fields.

### Run configuration and moved fields

Top-level `sorted_by` moved to `run_configuration.sort_order`, and
top-level `truncated_from` moved to `run_configuration.truncation`, which
is either `null` or an object:

```json
{ "limit": 1000, "original_count": 1204 }
```

`run_configuration` is a required object that records the effective
pipeline settings: `extractor`, `harmony_engine`, `cmyk_method`,
`distance_metric`, `cam16_viewing_conditions`, `max_colors`, `k`, `seed`,
`merge_delta_e`, `sample_cap`, `auto_palette_threshold`,
`auto_palette_size`, `sort_order`, and `truncation`. `k` is the cluster
count requested from perceptual clustering and `null` otherwise, for
example when the image had no more unique colors than the requested
palette size or when `extractor` is `"legacy"`; near-duplicate merging can
leave fewer colors in the output than `k`. `cam16_viewing_conditions`
records `xyz_white`, `l_adapting`, `y_background`, `surround`, and
`discount_illuminant`.

Design-token `$metadata` follows the same shape: `input_profile` and
`cmyk_profile` are records and `run_configuration` is present. DataFrame
exports from `output_format='dataframe'` attach `schema_version`,
`software_version`, `filename`, `dimensions`, `format`, `dominant_color`,
`input_profile`, `cmyk_profile`, and `run_configuration` under
`DataFrame.attrs`. Note that pandas does not preserve `attrs` across all
operations, so copy them explicitly when transforming a table.

## Python 3.10 support removed in v3.0.0

Version 3.0.0 requires Python 3.11 or newer because the minimum Pillow
version, 13.0.0, requires Python 3.11 or newer. Upgrade Python before
installing this release. The public Python and CLI APIs are unchanged.

## v1 to v2

Version 2.0.0 moves the tool’s algorithmic core to perceptually uniform
color science. The command-line surface is unchanged apart from new
flags; the breaking changes are in defaults, field names, and output
schemas. Each change below lists what breaks and how to keep the v1
behavior where one exists.

A `v1_compat` compatibility shim is planned for v2.3.0.

## `ColorInfo.frequency` is now `ColorInfo.weight`

The perceptual extractor reports cluster coverage, not raw pixel counts,
so the field was renamed. Update any code that reads `color.frequency`:

```python
# v1
print(color.frequency)
# v2
print(color.weight)
```

The JSON schema and the text reports follow the rename: the JSON key is
now `weight`, and the text report prints `Weight:` instead of
`Frequency:`. The `sort_by="frequency"` option keeps its name; it sorts
by weight.

## The default palette extractor is now perceptual clustering

`analyze_image()` defaults to deterministic k-means++ clustering in
OKLab with near-duplicate merging at CIEDE2000 2.2. On images with at
most 256 unique visible colors, the palette RGB values and weights match
v1's exact-counting path; harmonies, CMYK, and added metadata still use
v2 defaults. On high-color images the palette is perceptually clustered
to a bounded size instead of median-cut quantized, so RGB values, palette
sizes, and weights differ from v1.

```python
# v2 default
analyzer.analyze_image("photo.jpg")
# v1 behavior
analyzer.analyze_image("photo.jpg", extractor="legacy")
# or on the CLI
color-analysis photo.jpg output/ --extractor legacy
```

Extraction is deterministic: the same image always yields the same
palette. The seed is fixed (`clustering.KMEANS_SEED`).

## Harmonies are computed in OkLCh

`ColorHarmony.find_harmonies()` now rotates hue in OkLCh and maps
results into the sRGB gamut using the CSS Color 4 local-MINDE algorithm.
Harmony colors differ from v1 by construction: HSV hue steps are not
perceptually even, OkLCh steps are. The v1 engine remains available:

```python
ColorHarmony.find_harmonies(rgb, engine="hsv_legacy")
analyzer.analyze_image("photo.jpg", harmony_engine="hsv_legacy")
color-analysis photo.jpg output/ --harmony-engine hsv_legacy
```

## CMYK values are ICC-based (FOGRA39)

`ColorConverter.rgb_to_cmyk()` now converts through ICC profiles using
Pillow’s LittleCMS binding, from sRGB to the bundled ISO Coated v2 (ECI)
profile (FOGRA39) with perceptual rendering intent. Values differ from
the v1 formula, which performed no color management. The v1 formula
remains available:

```python
ColorConverter.rgb_to_cmyk(r, g, b, method="device_naive")
```

The v1 formula is also selectable end to end, so reports can carry
v1-style CMYK values:

```python
analyzer.analyze_image("photo.jpg", cmyk_method="device_naive")
color-analysis photo.jpg output/ --cmyk-method device_naive
```

A different press condition can be supplied with `--cmyk-profile PATH`
or the `profile` argument. The profile behind the values is recorded in
JSON output (`cmyk_profile`, now a provenance record with the display
name, source, and SHA-256) and in the CMYK label of text reports.

## The Tailwind artifact is now Tailwind v4 CSS

`--format css` emits `{name}_tailwind.css`, an `@theme` block with OkLCh
values for Tailwind CSS v4, instead of the v1 `{name}_tailwind.js`
config snippet. Import it after your `tailwindcss` import:

```css
@import "tailwindcss";
@import "./example.png_tailwind.css";
```

## JSON schema changes

Per color entry: `frequency` removed; `weight`, `oklch`, `wcag`, and
`apca` added. `wcag` holds contrast ratios against white, black, and the
dominant color with AA/AAA booleans; `apca` holds APCA Lc values marked
`"status": "experimental"`. Top level: `cmyk_profile` added. The W3C
Design Token file keeps HEX `$value`s and carries OkLCh, WCAG, and APCA
data under `$extensions["com.color-analysis-tool"]`.

APCA values are experimental and are not a WCAG conformance criterion;
do not cite them as conformance results.

## Legacy compatibility modules

The `color_analysis_tool.clustering` and `color_analysis_tool.exporters`
modules are deprecated compatibility shims. They remain available during the
4.x series and are scheduled for removal in 5.0. Use
`color_analysis_tool.extractors` for clustering APIs and
`color_analysis_tool.io` for output APIs. Their `__all__` lists contain public
names only; explicit imports of private helpers remain outside the supported
public API.
