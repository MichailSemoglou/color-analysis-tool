"""Exporters for analysis results: text, JSON, design tokens, and DataFrames.

This module holds the output layer of the tool. save_analysis writes an
ImageInfo as a text report, a JSON document, or three design-token files
(CSS custom properties, W3C Design Tokens JSON, Tailwind v4 @theme CSS),
and returns a pandas DataFrame when output_format is 'dataframe'. The
public entry point remains ImageAnalyzer.save_analysis, which delegates
here.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import stat
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from .._version import __version__
from ..accessibility import (
    APCA_STATUS,
    WCAG_AA_NORMAL,
    WCAG_AAA_NORMAL,
    WCAG_SCOPE_NORMAL_TEXT,
    ContrastAgainst,
    ContrastReport,
)
from ..color_spaces import (
    normalize_oklch,
    rgb_to_lab,
    rgb_to_oklab,
    rgb_to_oklch,
    rgb_to_xyz,
)
from ..color_spaces.converter import ColorConverter
from ..harmonics.harmony import HARMONY_ENGINE_LABELS
from ..provenance import (
    ANALYSIS_LIMITATIONS,
    ProfileRecord,
    TruncationRecord,
    analysis_assumptions,
)

if TYPE_CHECKING:
    import pandas as pd

    from ..analyzer import ColorInfo, ImageInfo, RunConfiguration

logger = logging.getLogger(__name__)

VALID_OUTPUT_FORMATS = {"txt", "json", "css", "dataframe"}
VALID_SORT_OPTIONS: set[str] = {"frequency", "hue", "saturation", "brightness"}
ANALYSIS_SCHEMA_VERSION = "2.0"

# Hard cap on colors written by file exporters (safety valve for max_colors=0)
MAX_OUTPUT_COLORS = 1000

# Column order of the DataFrame returned for output_format='dataframe';
# harmonies are nested lists and stay out of the tabular schema
_DATAFRAME_COLUMNS = (
    "hex",
    "rgb_r",
    "rgb_g",
    "rgb_b",
    "cmyk_c",
    "cmyk_m",
    "cmyk_y",
    "cmyk_k",
    "weight",
    "oklab_l",
    "oklab_a",
    "oklab_b",
    "oklch_l",
    "oklch_c",
    "oklch_h",
    "lab_l",
    "lab_a",
    "lab_b",
    "xyz_x",
    "xyz_y",
    "xyz_z",
    "wcag_scope",
    "wcag_aa_threshold",
    "wcag_aaa_threshold",
    "wcag_on_white_ratio",
    "wcag_on_white_aa",
    "wcag_on_white_aaa",
    "wcag_on_black_ratio",
    "wcag_on_black_aa",
    "wcag_on_black_aaa",
    "wcag_vs_dominant_ratio",
    "wcag_vs_dominant_aa",
    "wcag_vs_dominant_aaa",
    "apca_status",
    "apca_on_white",
    "apca_on_black",
    "alpha_policy",
    "background",
)


def _sanitize_display_name(name: str) -> str:
    """Return a filename safe to embed in generated reports and comments.

    Normalizes line breaks to spaces, drops non-printable characters, and
    strips block-comment terminators in a loop so neither control-character
    removal nor nesting can leave a terminator behind.
    """
    name = re.sub(r"[\r\n\u2028\u2029]+", " ", name)
    name = "".join(c for c in name if c.isprintable())
    while "*/" in name:
        name = name.replace("*/", "")
    return name


def _profile_label(profile: ProfileRecord) -> str:
    """Return a sanitized profile name with its provenance source."""
    return f"{_sanitize_display_name(profile.display_name)} [{profile.source}]"


def _safe_output_stem(name: str) -> str:
    """Return a filesystem-safe, collision-resistant stem for output files.

    Builds on the display sanitizer, additionally replacing path
    separators and the other characters Windows forbids in filenames
    (colons form drive-relative paths and name alternate data streams
    there). When sanitization modified the name, a stable digest of the
    original is appended so two different source files cannot overwrite
    each other.
    """
    safe = re.sub(r'[<>:"/\\|?*]+', "-", _sanitize_display_name(name))
    if safe != name:
        # os.fsencode preserves surrogate-escaped bytes from non-UTF-8
        # filenames, where str.encode("utf-8") would raise
        digest = hashlib.sha256(os.fsencode(name)).hexdigest()[:8]
        safe = f"{safe}-{digest}"
    return safe


def _oklch_string(oklch: tuple[float, float, float]) -> str:
    """CSS Color 4 oklch() notation for an OkLCh tuple."""
    return f"oklch({oklch[0]} {oklch[1]} {oklch[2]})"


def validate_sort_by(sort_by: object) -> str:
    """Return sort_by if it is a supported sort option.

    Args:
        sort_by: Candidate sort criterion.

    Returns:
        The validated sort criterion.

    Raises:
        ValueError: If sort_by is not a supported sort option.
    """
    if not isinstance(sort_by, str) or sort_by not in VALID_SORT_OPTIONS:
        raise ValueError(f"sort_by must be one of {sorted(VALID_SORT_OPTIONS)}, got {sort_by!r}")
    return sort_by


_STAGING_PREFIX = ".color-analysis-"
_RECOVERY_PREFIX = ".color-analysis-recovery-"
_STAGING_SUFFIX = ".tmp"


def _existing_mode(target: Path) -> int | None:
    """Return the permission bits of an existing destination, or None."""
    try:
        return stat.S_IMODE(target.stat().st_mode)
    except FileNotFoundError:
        return None


def _create_staging_file(directory: Path, mode: int) -> tuple[int, str]:
    """Create a uniquely named staging file in directory.

    The file is opened with the supplied permission bits so the kernel
    applies the process umask, avoiding any process-wide umask change.
    Existing destinations pass their own mode, so the staging file is
    never readable more widely than the report it replaces. A bounded
    prefix keeps long destination names within filesystem filename limits.

    Args:
        directory: Directory that will hold the staging file.
        mode: Requested permission bits before the process umask.

    Returns:
        Open file descriptor and path of the created staging file.

    Raises:
        OSError: If the file cannot be created.
    """
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    while True:
        name = f"{_STAGING_PREFIX}{secrets.token_hex(8)}{_STAGING_SUFFIX}"
        path = directory / name
        try:
            fd = os.open(path, flags, mode)
        except FileExistsError:
            continue
        return fd, str(path)


def _create_recovery_link(target: Path) -> str:
    """Create a hard-linked recovery copy without reading the target."""
    while True:
        name = f"{_RECOVERY_PREFIX}{secrets.token_hex(8)}{_STAGING_SUFFIX}"
        path = target.parent / name
        try:
            os.link(target, path)
        except FileExistsError:
            continue
        return str(path)


def _restore_original(target: Path, recovery_path: str | None) -> None:
    """Restore one original target or remove a new target during rollback."""
    if recovery_path is None:
        target.unlink(missing_ok=True)
        return
    os.replace(recovery_path, target)


def _rollback_replaced(replaced: list[Path], recovery_files: dict[Path, str | None]) -> set[str]:
    """Attempt every rollback and preserve recovery copies for failures."""
    preserved_recovery: set[str] = set()
    recovery_failures: list[tuple[Path, str | None, BaseException]] = []
    for target in reversed(replaced):
        recovery_path = recovery_files[target]
        try:
            _restore_original(target, recovery_path)
        except BaseException as restore_error:
            recovery_failures.append((target, recovery_path, restore_error))
            if recovery_path is not None:
                preserved_recovery.add(recovery_path)
    for target, recovery_path, failure in recovery_failures:
        logger.error(f"Rollback failed for {target}: {failure}")
        if recovery_path is not None:
            logger.error(f"Recovery copy preserved at {recovery_path}")
    return preserved_recovery


def _write_texts_atomic(files: list[tuple[Path, str]]) -> dict[Path, str]:
    """Write related text files as one recoverable transaction.

    Existing destinations keep their permission bits during staging and
    after replacement, so a private report is never staged with broader
    access; new files respect the process umask. Hard-linked recovery copies
    avoid requiring read access to existing reports. Failed restorations
    leave their recovery copies in place and are logged.

    Args:
        files: Pairs of destination path and text content.

    Returns:
        SHA-256 hex digests of the UTF-8 bytes written, keyed by destination.

    Raises:
        OSError: If staging, recovery-link creation, or replacement fails.
    """
    staged: list[tuple[str, Path]] = []
    modes: dict[Path, int | None] = {}
    recovery_files: dict[Path, str | None] = {}
    replaced: list[Path] = []
    preserved_recovery: set[str] = set()
    checksums: dict[Path, str] = {}
    try:
        for target, content in files:
            mode = _existing_mode(target)
            modes[target] = mode
            fd, tmp_name = _create_staging_file(target.parent, mode if mode is not None else 0o666)
            staged.append((tmp_name, target))
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
            if mode is not None:
                os.chmod(tmp_name, mode)
            checksums[target] = hashlib.sha256(content.encode("utf-8")).hexdigest()
        for _tmp_name, target in staged:
            recovery_files[target] = (
                _create_recovery_link(target) if modes[target] is not None else None
            )
        for tmp_name, target in staged:
            os.replace(tmp_name, target)
            replaced.append(target)
    except BaseException:
        preserved_recovery = _rollback_replaced(replaced, recovery_files)
        raise
    finally:
        for tmp_name, _target in staged:
            Path(tmp_name).unlink(missing_ok=True)
        for recovery_path in recovery_files.values():
            if recovery_path is not None and recovery_path not in preserved_recovery:
                Path(recovery_path).unlink(missing_ok=True)
    return checksums


def _wcag_entry(contrast: ContrastAgainst, background: str) -> dict[str, object]:
    """WCAG 2.2 fields of one contrast measurement as a JSON-ready dict."""
    return {
        "ratio": contrast.wcag_ratio,
        "background": background,
        "scope": WCAG_SCOPE_NORMAL_TEXT,
        "thresholds": {"aa": WCAG_AA_NORMAL, "aaa": WCAG_AAA_NORMAL},
        "aa": contrast.wcag_aa,
        "aaa": contrast.wcag_aaa,
    }


def _wcag_json(report: ContrastReport) -> dict[str, object]:
    """WCAG 2.2 contrast report as a JSON-ready dict."""
    return {
        "on_white": _wcag_entry(report.on_white, "white"),
        "on_black": _wcag_entry(report.on_black, "black"),
        "vs_dominant": (
            _wcag_entry(report.vs_dominant, "dominant_color") if report.vs_dominant else None
        ),
    }


def _apca_json(report: ContrastReport) -> dict[str, object]:
    """APCA Lc values as a JSON-ready dict, labeled experimental.

    APCA is a candidate method for future WCAG versions, not a WCAG 2.2
    conformance criterion; the status field must travel with the values.
    """
    return {
        "status": APCA_STATUS,
        "on_white": report.on_white.apca_lc,
        "on_black": report.on_black.apca_lc,
    }


def _contrast_dataframe_fields(contrast: ContrastReport | None) -> dict[str, object]:
    """Flatten a contrast report into DataFrame cell values."""
    if contrast is None:
        return {
            column: None for column in _DATAFRAME_COLUMNS if column.startswith(("wcag_", "apca_"))
        }
    vs_dominant = contrast.vs_dominant
    return {
        "wcag_scope": WCAG_SCOPE_NORMAL_TEXT,
        "wcag_aa_threshold": WCAG_AA_NORMAL,
        "wcag_aaa_threshold": WCAG_AAA_NORMAL,
        "wcag_on_white_ratio": contrast.on_white.wcag_ratio,
        "wcag_on_white_aa": contrast.on_white.wcag_aa,
        "wcag_on_white_aaa": contrast.on_white.wcag_aaa,
        "wcag_on_black_ratio": contrast.on_black.wcag_ratio,
        "wcag_on_black_aa": contrast.on_black.wcag_aa,
        "wcag_on_black_aaa": contrast.on_black.wcag_aaa,
        "wcag_vs_dominant_ratio": vs_dominant.wcag_ratio if vs_dominant else None,
        "wcag_vs_dominant_aa": vs_dominant.wcag_aa if vs_dominant else None,
        "wcag_vs_dominant_aaa": vs_dominant.wcag_aaa if vs_dominant else None,
        "apca_status": APCA_STATUS,
        "apca_on_white": contrast.on_white.apca_lc,
        "apca_on_black": contrast.on_black.apca_lc,
    }


def _dataframe_row(color: ColorInfo, configuration: RunConfiguration) -> dict[str, object]:
    """Build one DataFrame row from a ColorInfo entry and run configuration."""
    oklab = rgb_to_oklab(color.rgb)
    oklch = color.oklch
    lab = rgb_to_lab(color.rgb)
    xyz = rgb_to_xyz(color.rgb)
    row: dict[str, object] = {
        "hex": color.hex,
        "rgb_r": color.rgb[0],
        "rgb_g": color.rgb[1],
        "rgb_b": color.rgb[2],
        "cmyk_c": color.cmyk[0],
        "cmyk_m": color.cmyk[1],
        "cmyk_y": color.cmyk[2],
        "cmyk_k": color.cmyk[3],
        "weight": color.weight,
        "oklab_l": oklab[0],
        "oklab_a": oklab[1],
        "oklab_b": oklab[2],
        "oklch_l": oklch[0],
        "oklch_c": oklch[1],
        "oklch_h": oklch[2],
        "lab_l": lab[0],
        "lab_a": lab[1],
        "lab_b": lab[2],
        "xyz_x": xyz[0],
        "xyz_y": xyz[1],
        "xyz_z": xyz[2],
    }
    row.update(_contrast_dataframe_fields(color.contrast))
    row["alpha_policy"] = configuration.alpha_policy
    row["background"] = configuration.background
    return row


def _effective_run_configuration(
    image_info: ImageInfo, sort_by: str, truncated_from: int | None
) -> RunConfiguration:
    """Return the run configuration with export-time sort and truncation."""
    truncation = (
        TruncationRecord(limit=MAX_OUTPUT_COLORS, original_count=truncated_from)
        if truncated_from is not None
        else None
    )
    return replace(image_info.run_configuration, sort_order=sort_by, truncation=truncation)


def _run_configuration_summary(configuration: RunConfiguration) -> str:
    """Return a single-line human-readable summary of the run configuration."""
    truncation = configuration.truncation
    truncation_text = (
        f"first {truncation.limit} of {truncation.original_count} colors"
        if truncation is not None
        else "none"
    )
    analysis_truncation = configuration.analysis_truncation
    analysis_truncation_text = (
        f"most frequent {analysis_truncation.limit} of {analysis_truncation.original_count} colors"
        if analysis_truncation is not None
        else "none"
    )
    background_text = configuration.background if configuration.background is not None else "none"
    k = "none" if configuration.k is None else configuration.k
    max_pixels = "none" if configuration.max_pixels is None else configuration.max_pixels
    max_memory_mb = "none" if configuration.max_memory_mb is None else configuration.max_memory_mb
    time_budget_seconds = (
        "none" if configuration.time_budget_seconds is None else configuration.time_budget_seconds
    )
    return (
        f"Run Configuration: extractor={configuration.extractor}, "
        f"harmony_engine={configuration.harmony_engine}, "
        f"cmyk_method={configuration.cmyk_method}, "
        f"distance_metric={configuration.distance_metric}, "
        f"alpha_policy={configuration.alpha_policy}, background={background_text}, "
        f"max_colors={configuration.max_colors}, k={k}, "
        f"seed={configuration.seed}, truncation={truncation_text}, "
        f"max_pixels={max_pixels}, max_memory_mb={max_memory_mb}, "
        f"time_budget_seconds={time_budget_seconds}, "
        f"analysis_truncation={analysis_truncation_text}, "
        f"allow_large_images={configuration.allow_large_images}"
    )


def _alpha_policy_note(configuration: RunConfiguration) -> str:
    """Return the CSS header note describing the alpha policy."""
    if configuration.alpha_policy == "visible":
        return "visible (raw RGB for nonzero alpha); background: none"
    return f"composite over {configuration.background} before weighting and contrast"


def _provenance_records(
    image_info: ImageInfo, sort_by: str, truncated_from: int | None = None
) -> dict[str, object]:
    """Return profile, run configuration, limitations, and assumptions as dicts."""
    configuration = _effective_run_configuration(image_info, sort_by, truncated_from)
    return {
        "input_profile": image_info.input_profile.to_dict(),
        "cmyk_profile": image_info.cmyk_profile.to_dict(),
        "run_configuration": configuration.to_dict(),
        "limitations": list(ANALYSIS_LIMITATIONS),
        "assumptions": list(
            analysis_assumptions(configuration.alpha_policy, configuration.background)
        ),
    }


def _analysis_dataframe(image_info: ImageInfo, sort_by: str) -> pd.DataFrame:
    """Return the palette as a DataFrame with one row per color.

    pandas is imported lazily so the base install keeps Pillow and tqdm as
    its only runtime dependencies. Run provenance is attached to
    DataFrame.attrs as initial metadata, while alpha_policy and background
    are also emitted as columns alongside the color data. pandas does not
    preserve attrs across all operations, so copy them explicitly when
    transforming a table.
    """
    try:
        import pandas as pd
    except ImportError as exc:
        raise ImportError(
            "pandas is required for output_format='dataframe'; "
            "install it with: pip install 'color-analysis-tool[pandas]'"
        ) from exc

    configuration = _effective_run_configuration(image_info, sort_by, None)
    rows = [_dataframe_row(color, configuration) for color in image_info.colors]
    frame = pd.DataFrame(rows, columns=list(_DATAFRAME_COLUMNS))
    frame.attrs.update(
        {
            "schema_version": ANALYSIS_SCHEMA_VERSION,
            "software_version": __version__,
            "filename": image_info.filename,
            "dimensions": {
                "width": image_info.dimensions[0],
                "height": image_info.dimensions[1],
            },
            "format": image_info.format,
            "dominant_color": (
                list(image_info.dominant_color) if image_info.dominant_color else None
            ),
            **_provenance_records(image_info, sort_by, None),
        }
    )
    return frame


def save_analysis(
    output_dir: str | Path,
    image_info: ImageInfo,
    sort_by: str | None = None,
    output_format: str = "txt",
    input_base: Path | None = None,
    file_path: Path | None = None,
    _output_checksums: dict[Path, str] | None = None,
) -> pd.DataFrame | None:
    """Save analysis results to a file or return a DataFrame.

    Args:
        output_dir: Root directory where analysis files will be saved.
            Unused when output_format is 'dataframe'; no files are written.
        image_info: ImageInfo object containing the analysis results.
        sort_by: The sorting criterion recorded in the output. Defaults to
            image_info.sort_by, the criterion used when the palette was
            analyzed.
        output_format: Output format - 'txt' (default), 'json', 'css', or
            'dataframe'. 'css' emits three files: a CSS custom-properties
            stylesheet, a W3C Design Token JSON file, and a Tailwind CSS v4
            @theme file. 'dataframe' returns a pandas DataFrame with one row
            per color, flattened RGB, CMYK, OKLab, OkLCh, CIELAB, CIE XYZ,
            WCAG 2.2, and APCA columns, with profile, run-configuration,
            limitation, and assumption provenance in DataFrame.attrs; pandas
            does not preserve attrs across all operations, so copy them
            explicitly when transforming a table; the installed pandas
            package is required.
        input_base: Base input directory used to mirror subdirectory
            structure inside output_dir for batch processing.
        file_path: Original file path; used with input_base to compute
            the relative subdirectory for output.

        _output_checksums: Internal mapping populated with output SHA-256
            digests for batch manifests.

    Returns:
        A pandas DataFrame for output_format='dataframe'; otherwise None.

    Raises:
        ValueError: If output_format is not recognized or sort_by is not a
            supported sort option.
        ImportError: If output_format='dataframe' and pandas is not installed.
    """
    if output_format not in VALID_OUTPUT_FORMATS:
        raise ValueError(
            f"output_format must be one of {VALID_OUTPUT_FORMATS}, got {output_format!r}"
        )
    if sort_by is None:
        sort_by = image_info.sort_by
    sort_by = validate_sort_by(sort_by)

    if output_format == "dataframe":
        return _analysis_dataframe(image_info, sort_by)

    # Safety valve: bound file exporter output even for unbounded analyses
    # (max_colors=0 on a high-color image)
    truncated_from: int | None = None
    if len(image_info.colors) > MAX_OUTPUT_COLORS:
        truncated_from = len(image_info.colors)
        logger.warning(
            f"Truncating output to the first {MAX_OUTPUT_COLORS} of "
            f"{truncated_from} colors; use max_colors to bound the palette"
        )
        image_info = replace(image_info, colors=image_info.colors[:MAX_OUTPUT_COLORS])

    output_dir = Path(output_dir)

    # Mirror subdirectory structure when batch-processing
    if input_base is not None and file_path is not None:
        try:
            rel = file_path.parent.relative_to(input_base)
            output_dir = output_dir / rel
        except ValueError:
            pass  # file_path not under input_base - write flat

    output_dir.mkdir(parents=True, exist_ok=True)

    stem = f"{_safe_output_stem(image_info.filename)}_analysis"

    if output_format == "json":
        checksums = _save_json(output_dir / f"{stem}.json", image_info, sort_by, truncated_from)
    elif output_format == "css":
        checksums = _save_css(output_dir, image_info, sort_by, truncated_from)
    else:
        checksums = _save_txt(output_dir / f"{stem}.txt", image_info, sort_by, truncated_from)
    if _output_checksums is not None:
        _output_checksums.update(checksums)
    return None


def _save_txt(
    output_file: Path,
    image_info: ImageInfo,
    sort_by: str,
    truncated_from: int | None = None,
) -> dict[Path, str]:
    """Write the analysis as a plain text report.

    Args:
        output_file: Destination file path.
        image_info: ImageInfo object containing the analysis results.
        sort_by: The sorting criterion used (recorded in the header and
            in the run configuration).
        truncated_from: When set, the original color count before
            truncation; a note is recorded in the report.
    """
    cmyk_profile = _profile_label(image_info.cmyk_profile)
    configuration = _effective_run_configuration(image_info, sort_by, truncated_from)
    contrast_scope = (
        f"normal text; AA threshold {WCAG_AA_NORMAL}:1, AAA threshold {WCAG_AAA_NORMAL}:1"
    )
    lines = [
        f"Image Analysis for {_sanitize_display_name(image_info.filename)}",
        f"Dimensions: {image_info.dimensions[0]}x{image_info.dimensions[1]}",
        f"Format: {image_info.format}",
        f"Input Profile: {_profile_label(image_info.input_profile)}",
        _run_configuration_summary(configuration),
    ]

    if image_info.dominant_color:
        lines.append(f"Dominant Color: RGB{image_info.dominant_color}")

    if truncated_from:
        lines.append(
            f"Note: truncated to the first {MAX_OUTPUT_COLORS} of {truncated_from} colors."
        )

    lines.append("")
    lines.append(f"Colors (sorted by {sort_by}):")
    for idx, color in enumerate(image_info.colors, 1):
        lines.append("")
        lines.append(f"Color #{idx}:")
        lines.append(f"  RGB: {color.rgb}")
        lines.append(f"  HEX: {color.hex}")
        lines.append(f"  CMYK ({cmyk_profile}): {color.cmyk}")
        lines.append(f"  OkLCh: {_oklch_string(color.oklch)}")
        lines.append(f"  Weight: {color.weight}%")

        if color.contrast:
            on_white = color.contrast.on_white
            on_black = color.contrast.on_black
            lines.append(
                f"  Contrast on white ({contrast_scope}): {on_white.wcag_ratio}:1 "
                f"(AA: {'yes' if on_white.wcag_aa else 'no'}, "
                f"AAA: {'yes' if on_white.wcag_aaa else 'no'})"
            )
            lines.append(
                f"  Contrast on black ({contrast_scope}): {on_black.wcag_ratio}:1 "
                f"(AA: {'yes' if on_black.wcag_aa else 'no'}, "
                f"AAA: {'yes' if on_black.wcag_aaa else 'no'})"
            )
            if color.contrast.vs_dominant:
                vs_dom = color.contrast.vs_dominant
                r, g, b = vs_dom.background
                lines.append(
                    f"  Contrast vs dominant RGB({r}, {g}, {b}) ({contrast_scope}): "
                    f"{vs_dom.wcag_ratio}:1 (AA: {'yes' if vs_dom.wcag_aa else 'no'}, "
                    f"AAA: {'yes' if vs_dom.wcag_aaa else 'no'})"
                )
            lines.append(
                f"  APCA Lc ({APCA_STATUS}): on white {on_white.apca_lc}, "
                f"on black {on_black.apca_lc}"
            )

        if color.harmonies:
            lines.append("")
            harmony_label = HARMONY_ENGINE_LABELS.get(
                configuration.harmony_engine, configuration.harmony_engine
            )
            lines.append(f"  Harmony Candidates ({harmony_label}):")
            for harmony_type, harmony_colors in color.harmonies.items():
                lines.append(f"    {harmony_type.capitalize()}:")
                for harmony_color in harmony_colors:
                    lines.append(f"      RGB{harmony_color}")

    checksums = _write_texts_atomic([(output_file, "\n".join(lines) + "\n")])
    logger.info(f"Analysis saved to {output_file}")
    return checksums


def _save_json(
    output_file: Path,
    image_info: ImageInfo,
    sort_by: str,
    truncated_from: int | None = None,
) -> dict[Path, str]:
    """Write the analysis as a JSON document.

    Args:
        output_file: Destination file path.
        image_info: ImageInfo object containing the analysis results.
        sort_by: The sorting criterion used (recorded in the run
            configuration).
        truncated_from: When set, the original color count before
            truncation; recorded in the run configuration truncation record.
    """
    data: dict[str, object] = {
        "schema_version": ANALYSIS_SCHEMA_VERSION,
        "software_version": __version__,
        "filename": image_info.filename,
        "dimensions": {"width": image_info.dimensions[0], "height": image_info.dimensions[1]},
        "format": image_info.format,
        **_provenance_records(image_info, sort_by, truncated_from),
        "dominant_color": list(image_info.dominant_color) if image_info.dominant_color else None,
        "colors": [
            {
                "rgb": list(c.rgb),
                "hex": c.hex,
                "cmyk": list(c.cmyk),
                "weight": c.weight,
                "oklch": list(c.oklch),
                "wcag": _wcag_json(c.contrast) if c.contrast else None,
                "apca": _apca_json(c.contrast) if c.contrast else None,
                "harmonies": {k: [list(v) for v in vs] for k, vs in c.harmonies.items()},
            }
            for c in image_info.colors
        ],
    }
    checksums = _write_texts_atomic([(output_file, json.dumps(data, indent=2))])
    logger.info(f"Analysis saved to {output_file}")
    return checksums


def _save_css(
    output_dir: Path,
    image_info: ImageInfo,
    sort_by: str,
    truncated_from: int | None = None,
) -> dict[Path, str]:
    """Save palette as CSS custom properties, W3C Design Tokens, and Tailwind v4 theme.

    Three files are written to output_dir:
    - {filename}_tokens.css   - CSS custom properties (HEX and OkLCh)
    - {filename}_tokens.json  - W3C Design Token Community Group format
    - {filename}_tailwind.css - Tailwind CSS v4 @theme block

    Args:
        output_dir: Directory to write the three token files into.
        image_info: ImageInfo object containing the analysis results.
        sort_by: The sorting criterion used (recorded in the CSS header).
        truncated_from: When set, the original color count before
            truncation; a note is recorded in all three files.
    """
    stem = _safe_output_stem(image_info.filename)
    colors = image_info.colors
    input_profile = _profile_label(image_info.input_profile)
    alpha_note = _alpha_policy_note(
        _effective_run_configuration(image_info, sort_by, truncated_from)
    )

    # --- CSS custom properties -----------------------------------------
    css_lines = [
        f"/* Color palette extracted from {stem} by Image Color Analysis Tool */",
        f"/* {len(colors)} colors, sorted by {sort_by} */",
        f"/* Input profile: {input_profile} */",
        f"/* Alpha policy: {alpha_note} */",
    ]
    if truncated_from:
        css_lines.append(
            f"/* Note: truncated to the first {MAX_OUTPUT_COLORS} of {truncated_from} colors */"
        )
    css_lines.append(
        "/* WCAG ratios: normal text scope vs white/black "
        "(AA 4.5:1, AAA 7.0:1); large text and non-text not evaluated */"
    )
    css_lines.append(":root {")
    for idx, color in enumerate(colors, 1):
        r, g, b = color.rgb
        css_lines.append(
            f"  --color-{idx}: {color.hex};  /* RGB({r}, {g}, {b}) | {color.weight}% */"
        )
        css_lines.append(f"  --color-{idx}-oklch: {_oklch_string(color.oklch)};")
        if color.contrast:
            css_lines.append(
                f"  --color-{idx}-contrast-on-white: {color.contrast.on_white.wcag_ratio};"
            )
            css_lines.append(
                f"  --color-{idx}-contrast-on-black: {color.contrast.on_black.wcag_ratio};"
            )
    if image_info.dominant_color:
        css_lines.append(
            f"  --color-dominant: {ColorConverter.rgb_to_hex(image_info.dominant_color)};"
        )
        css_lines.append(
            f"  --color-dominant-oklch: "
            f"{_oklch_string(normalize_oklch(rgb_to_oklch(image_info.dominant_color)))};"
        )
    css_lines.append("}")
    css_file = output_dir / f"{stem}_tokens.css"

    # --- W3C Design Token Community Group format -----------------------
    # Spec: https://design-tokens.github.io/community-group/format/
    token_dict: dict[str, object] = {}
    for idx, color in enumerate(colors, 1):
        token: dict[str, object] = {
            "$type": "color",
            "$value": color.hex,
            "$description": (
                f"RGB({color.rgb[0]}, {color.rgb[1]}, {color.rgb[2]}) | {color.weight}% of image"
            ),
        }
        extensions: dict[str, object] = {"oklch": _oklch_string(color.oklch)}
        if color.contrast:
            extensions["wcag"] = _wcag_json(color.contrast)
            extensions["apca"] = _apca_json(color.contrast)
        token["$extensions"] = {"com.color-analysis-tool": extensions}
        token_dict[f"color-{idx}"] = token
    if image_info.dominant_color:
        token_dict["color-dominant"] = {
            "$type": "color",
            "$value": ColorConverter.rgb_to_hex(image_info.dominant_color),
            "$description": "Highest-weight color in the image",
        }
    metadata: dict[str, object] = {
        "source": stem,
        **_provenance_records(image_info, sort_by, truncated_from),
    }
    tokens_wrapper = {
        "$schema": "https://design-tokens.github.io/community-group/format/",
        "$metadata": metadata,
        "palette": token_dict,
    }
    tokens_file = output_dir / f"{stem}_tokens.json"

    # --- Tailwind CSS v4 @theme block ----------------------------------
    # Tailwind v4 is CSS-first: colors live in an @theme block, not in
    # tailwind.config.js. Values use OkLCh, the notation of Tailwind's
    # own default palette. The key derives from the filename and becomes
    # a class-name fragment, so runs of characters invalid in CSS
    # identifiers (spaces, dots, etc.) are replaced with hyphens
    tw_key = re.sub(r"[^A-Za-z0-9_-]+", "-", stem)
    tw_lines = [
        f"/* Tailwind CSS v4 palette - extracted from {stem} */",
        f'/* Import after your tailwindcss import: @import "./{stem}_tailwind.css"; */',
        f"/* Input profile: {input_profile} */",
        f"/* Alpha policy: {alpha_note} */",
    ]
    if truncated_from:
        tw_lines.append(
            f"/* Note: truncated to the first {MAX_OUTPUT_COLORS} of {truncated_from} colors */"
        )
    tw_lines.append("@theme {")
    for idx, color in enumerate(colors, 1):
        tw_lines.append(
            f"  --color-{tw_key}-{idx}: {_oklch_string(color.oklch)};  /* {color.weight}% */"
        )
    if image_info.dominant_color:
        tw_lines.append(
            f"  --color-{tw_key}-dominant: "
            f"{_oklch_string(normalize_oklch(rgb_to_oklch(image_info.dominant_color)))};"
        )
    tw_lines.append("}")
    tw_file = output_dir / f"{stem}_tailwind.css"

    checksums = _write_texts_atomic(
        [
            (css_file, "\n".join(css_lines)),
            (tokens_file, json.dumps(tokens_wrapper, indent=2)),
            (tw_file, "\n".join(tw_lines)),
        ]
    )
    logger.info(f"CSS tokens saved to {css_file}")
    logger.info(f"Design tokens saved to {tokens_file}")
    logger.info(f"Tailwind theme saved to {tw_file}")
    return checksums
