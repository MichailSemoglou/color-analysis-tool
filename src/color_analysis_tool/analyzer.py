"""Core image analysis pipeline and backward-compatible imports."""

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from PIL import Image
from tqdm import tqdm

from . import accessibility, color_spaces
from .color_spaces.converter import (
    CMYK,
    DEFAULT_CMYK_PROFILE,
    DEFAULT_CMYK_PROFILE_NAME,
    DEVICE_NAIVE_CMYK_PROFILE_NAME,
    ColorConverter,
    _cmyk_batch_with_record,
    cmyk_profile_record,
)
from .color_spaces.core import RGB
from .color_spaces.ingestion import InputProfileError, convert_image_to_srgb
from .extractors import clustering
from .extractors.pixels import (
    _count_visible_rgb,
    _quantize_preserving_alpha,
    _unique_visible_exceeds,
)
from .harmonics import ColorHarmony
from .io import exporters
from .io import manifest as batch_manifest
from .provenance import ProfileRecord, TruncationRecord

__all__ = [
    "AUTO_PALETTE_SIZE",
    "AUTO_PALETTE_THRESHOLD",
    "CMYK",
    "DEFAULT_CMYK_PROFILE",
    "DEFAULT_CMYK_PROFILE_NAME",
    "DEVICE_NAIVE_CMYK_PROFILE_NAME",
    "HARMONY_LIMIT",
    "RGB",
    "RGBA",
    "OutputChecksum",
    "VALID_CMYK_METHODS",
    "VALID_EXTRACTORS",
    "VALID_SORT_OPTIONS",
    "BatchOutcome",
    "BatchResult",
    "ColorConverter",
    "ColorHarmony",
    "ColorInfo",
    "ImageAnalyzer",
    "ImageInfo",
    "ProfileRecord",
    "RunConfiguration",
    "TruncationRecord",
]

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    import pandas as pd

RGBA = tuple[int, int, int, int]

VALID_SORT_OPTIONS: set[str] = exporters.VALID_SORT_OPTIONS

# Palette extraction engines: perceptual OKLab clustering (v2 default)
# or the v1 exact-counting pipeline
VALID_EXTRACTORS = {"perceptual", "legacy"}

# CMYK conversion methods: ICC color management (v2 default) or the v1
# device-naive formula
VALID_CMYK_METHODS = {"icc", "device_naive"}

# Number of top colors for which harmonies are computed
HARMONY_LIMIT = 50

# Automatic palette bounds used when max_colors="auto": analyze every unique
# visible color up to the threshold; beyond it, reduce to the palette size
# (clustering under the perceptual extractor, quantization under legacy)
AUTO_PALETTE_THRESHOLD = 256
AUTO_PALETTE_SIZE = 32


def _validate_analysis_options(
    sort_by: str,
    max_colors: int | str,
    extractor: str,
    harmony_engine: str,
    cmyk_method: str,
) -> None:
    """Validate analysis options shared by analyze_image and batch_process."""
    exporters.validate_sort_by(sort_by)
    if isinstance(max_colors, str):
        if max_colors != "auto":
            raise ValueError(f"max_colors must be 'auto' or an integer 0-256, got {max_colors!r}")
    elif (
        isinstance(max_colors, bool)
        or not isinstance(max_colors, int)
        or not 0 <= max_colors <= 256
    ):
        raise ValueError(f"max_colors must be between 0 and 256, got {max_colors!r}")
    if extractor not in VALID_EXTRACTORS:
        raise ValueError(f"extractor must be one of {VALID_EXTRACTORS}, got {extractor!r}")
    if harmony_engine not in ColorHarmony.VALID_ENGINES:
        raise ValueError(
            f"harmony_engine must be one of {ColorHarmony.VALID_ENGINES}, got {harmony_engine!r}"
        )
    if cmyk_method not in VALID_CMYK_METHODS:
        raise ValueError(f"cmyk_method must be one of {VALID_CMYK_METHODS}, got {cmyk_method!r}")


@dataclass
class ColorInfo:
    """Data class to store information about a single color.

    Attributes:
        rgb: RGB color values as a tuple of (red, green, blue)
        hex: Hexadecimal color representation
        cmyk: CMYK color values as a tuple of (cyan, magenta, yellow,
            black) percentages; ICC-based (FOGRA39) by default
        weight: Percentage of visible image pixels covered by this color
            (cluster weight for the perceptual extractor, exact pixel
            frequency otherwise)
        oklch: OkLCh coordinates (L in 0-1, C >= 0, H in degrees 0-360),
            rounded to 4 decimal places; achromatic colors report hue 0
        harmonies: Dictionary of color harmony types to lists of RGB colors
        contrast: WCAG 2.2 and APCA contrast report against white, black,
            and the dominant color
    """

    rgb: RGB
    hex: str
    cmyk: CMYK
    weight: float
    oklch: color_spaces.OKLCh
    harmonies: dict[str, list[RGB]]
    contrast: accessibility.ContrastReport | None = None


def _default_input_profile() -> ProfileRecord:
    """Return the provenance record for an untagged sRGB source image."""
    return ProfileRecord(display_name="sRGB", source="assumed")


def _default_cmyk_profile() -> ProfileRecord:
    """Return the provenance record for the bundled FOGRA39 profile."""
    return cmyk_profile_record(method="icc", profile=None)


@dataclass(frozen=True)
class RunConfiguration:
    """Provenance record of the effective analysis pipeline settings.

    Attributes:
        extractor: Palette extraction engine ('perceptual' or 'legacy').
        harmony_engine: Harmony engine ('oklch' or 'hsv_legacy').
        cmyk_method: CMYK conversion method ('icc' or 'device_naive').
        distance_metric: Color-difference metric used for cluster merging.
        cam16_viewing_conditions: Viewing conditions declared for CAM16.
        max_colors: Requested palette size control ('auto' or 0-256).
        k: Requested cluster count passed to perceptual clustering; None
            when the palette was counted exactly or clustering was
            skipped. Near-duplicate merging can reduce the output below k.
        seed: Random seed for subsampling and k-means++ initialization.
        merge_delta_e: Near-duplicate merge threshold in the active metric.
        sample_cap: Maximum unique colors drawn for clustering.
        auto_palette_threshold: Unique-color count above which 'auto'
            reduces the palette.
        auto_palette_size: Palette size chosen for 'auto' above the threshold.
        sort_order: Criterion used to sort colors in the output.
        truncation: Output truncation record, or None when not truncated.
    """

    extractor: str = "perceptual"
    harmony_engine: str = "oklch"
    cmyk_method: str = "icc"
    distance_metric: str = color_spaces.DEFAULT_DISTANCE
    cam16_viewing_conditions: color_spaces.ViewingConditions = color_spaces.SRGB_VIEWING_CONDITIONS
    max_colors: int | str = "auto"
    k: int | None = None
    seed: int = clustering.KMEANS_SEED
    merge_delta_e: float = clustering.MERGE_DELTA_E
    sample_cap: int = clustering.SAMPLE_CAP
    auto_palette_threshold: int = AUTO_PALETTE_THRESHOLD
    auto_palette_size: int = AUTO_PALETTE_SIZE
    sort_order: str = "frequency"
    truncation: TruncationRecord | None = None

    def to_dict(self) -> dict[str, object]:
        """Return the configuration as a JSON-ready dictionary."""
        conditions = self.cam16_viewing_conditions
        surround = conditions.surround
        return {
            "extractor": self.extractor,
            "harmony_engine": self.harmony_engine,
            "cmyk_method": self.cmyk_method,
            "distance_metric": self.distance_metric,
            "cam16_viewing_conditions": {
                "xyz_white": list(conditions.xyz_white),
                "l_adapting": conditions.l_adapting,
                "y_background": conditions.y_background,
                "surround": {
                    "f": surround.f,
                    "c": surround.c,
                    "n_c": surround.n_c,
                },
                "discount_illuminant": conditions.discount_illuminant,
            },
            "max_colors": self.max_colors,
            "k": self.k,
            "seed": self.seed,
            "merge_delta_e": self.merge_delta_e,
            "sample_cap": self.sample_cap,
            "auto_palette_threshold": self.auto_palette_threshold,
            "auto_palette_size": self.auto_palette_size,
            "sort_order": self.sort_order,
            "truncation": (self.truncation.to_dict() if self.truncation is not None else None),
        }


@dataclass
class ImageInfo:
    """Data class to store analysis results for an image.

    Attributes:
        filename: Name of the analyzed image file
        dimensions: Image dimensions as (width, height)
        format: Image file format (e.g., 'JPEG', 'PNG')
        colors: List of ColorInfo objects for all colors in the image
        dominant_color: RGB values of the highest-weight color
        cmyk_profile: Provenance record of the CMYK profile or formula:
            the bundled FOGRA39 profile by default, the supplied profile
            file for a custom profile, or the device-naive formula
        input_profile: Provenance record of the source ICC profile used
            during ingestion; defaults to the assumed sRGB working space
        sort_by: Sorting criterion used when the palette was analyzed
        run_configuration: Effective pipeline settings recorded for
            provenance and reproducibility
    """

    filename: str
    dimensions: tuple[int, int]
    format: str
    colors: list[ColorInfo]
    dominant_color: RGB | None = None
    cmyk_profile: ProfileRecord = field(default_factory=_default_cmyk_profile)
    input_profile: ProfileRecord = field(default_factory=_default_input_profile)
    sort_by: str = "frequency"
    run_configuration: RunConfiguration = field(default_factory=RunConfiguration)


@dataclass(frozen=True)
class _AnalysisOptions:
    """Internal options shared by analysis and batch helper functions."""

    sort_by: str = "frequency"
    max_colors: int | str = "auto"
    extractor: str = "perceptual"
    harmony_engine: str = "oklch"
    cmyk_profile: str | Path | None = None
    cmyk_method: str = "icc"
    input_profile: str | Path | None = None
    output_format: str = "txt"
    fail_fast: bool = False

    def validate(self) -> None:
        """Validate the shared analysis selectors."""
        _validate_analysis_options(
            sort_by=self.sort_by,
            max_colors=self.max_colors,
            extractor=self.extractor,
            harmony_engine=self.harmony_engine,
            cmyk_method=self.cmyk_method,
        )

    def run_configuration(self, effective_k: int | None) -> RunConfiguration:
        """Return the public provenance record for one analysis."""
        return RunConfiguration(
            extractor=self.extractor,
            harmony_engine=self.harmony_engine,
            cmyk_method=self.cmyk_method,
            max_colors=self.max_colors,
            k=effective_k,
            sort_order=self.sort_by,
        )

    def manifest_dict(self) -> dict[str, object]:
        """Return batch options as JSON-ready values."""
        return {
            "sort_by": self.sort_by,
            "max_colors": self.max_colors,
            "output_format": self.output_format,
            "extractor": self.extractor,
            "harmony_engine": self.harmony_engine,
            "cmyk_profile": str(self.cmyk_profile) if self.cmyk_profile is not None else None,
            "cmyk_method": self.cmyk_method,
            "input_profile": str(self.input_profile) if self.input_profile is not None else None,
            "fail_fast": self.fail_fast,
        }


def _open_analysis_image(
    file_path: Path,
    input_profile: str | Path | None,
    raise_errors: bool,
) -> tuple[Image.Image, ProfileRecord, str, tuple[int, int]] | None:
    """Open and convert one image, retaining its source metadata."""
    try:
        with Image.open(file_path) as img:
            original_format = img.format or "UNKNOWN"
            dimensions = img.size
            image, input_profile_record = convert_image_to_srgb(img, input_profile)
    except InputProfileError:
        raise
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        if raise_errors:
            raise
        logger.error(f"Error opening {file_path}: {exc}")
        return None
    return image, input_profile_record, original_format, dimensions


def _weighted_entries(rgb_counts: dict[RGB, int]) -> list[tuple[RGB, float]]:
    """Convert visible RGB counts to percentage weights."""
    visible_pixels = sum(rgb_counts.values())
    return [
        (rgb, round(100 * count / visible_pixels, 2) if visible_pixels else 0.0)
        for rgb, count in rgb_counts.items()
    ]


def _extract_legacy_entries(
    image: Image.Image,
    file_path: Path,
    max_colors: int | str,
) -> list[tuple[RGB, float]]:
    """Extract exact or median-cut entries with the legacy pipeline."""
    if isinstance(max_colors, str):
        if _unique_visible_exceeds(image, AUTO_PALETTE_THRESHOLD):
            logger.info(
                f"{file_path}: more than {AUTO_PALETTE_THRESHOLD} unique "
                f"visible colors, quantizing to {AUTO_PALETTE_SIZE} (auto palette)"
            )
            image = _quantize_preserving_alpha(image, AUTO_PALETTE_SIZE)
    elif max_colors > 0:
        image = _quantize_preserving_alpha(image, max_colors)
    return _weighted_entries(_count_visible_rgb(image))


def _extract_perceptual_entries(
    image: Image.Image,
    max_colors: int | str,
) -> tuple[list[tuple[RGB, float]], int | None]:
    """Extract exact or clustered entries with the perceptual pipeline."""
    rgb_counts = _count_visible_rgb(image)
    if isinstance(max_colors, str):
        k = None if len(rgb_counts) <= AUTO_PALETTE_THRESHOLD else AUTO_PALETTE_SIZE
    elif max_colors == 0:
        k = None
    else:
        k = max_colors
    if k is None or len(rgb_counts) <= k:
        return _weighted_entries(rgb_counts), None
    clusters = clustering.extract_palette(
        rgb_counts,
        k,
        seed=clustering.KMEANS_SEED,
        distance=color_spaces.DEFAULT_DISTANCE,
    )
    return [(cluster.rgb, cluster.weight) for cluster in clusters], k


def _extract_entries(
    image: Image.Image,
    file_path: Path,
    options: _AnalysisOptions,
) -> tuple[list[tuple[RGB, float]], int | None]:
    """Extract palette entries with the selected engine."""
    if options.extractor == "legacy":
        return _extract_legacy_entries(image, file_path, options.max_colors), None
    return _extract_perceptual_entries(image, options.max_colors)


def _build_image_info(
    file_path: Path,
    dimensions: tuple[int, int],
    original_format: str,
    input_profile_record: ProfileRecord,
    entries: list[tuple[RGB, float]],
    effective_k: int | None,
    options: _AnalysisOptions,
) -> ImageInfo:
    """Enrich and assemble one analyzed image result."""
    if not entries:
        logger.warning(f"{file_path} has no visible (non-transparent) pixels")

    entries.sort(key=lambda item: (-item[1], item[0]))
    dominant_color: RGB | None = entries[0][0] if entries else None
    oklch_values = {rgb: color_spaces.rgb_to_oklch(rgb) for rgb, _ in entries}
    if options.sort_by == "hue":
        entries.sort(
            key=lambda item: (
                0.0 if item[0][0] == item[0][1] == item[0][2] else oklch_values[item[0]][2]
            )
        )
    elif options.sort_by == "saturation":
        entries.sort(key=lambda item: oklch_values[item[0]][1], reverse=True)
    elif options.sort_by == "brightness":
        entries.sort(key=lambda item: oklch_values[item[0]][0], reverse=True)

    # Explicit profiles are read once so provenance and conversion share bytes.
    cmyk_record, cmyk_values = _cmyk_batch_with_record(
        [rgb for rgb, _ in entries], method=options.cmyk_method, profile=options.cmyk_profile
    )
    colors: list[ColorInfo] = []
    for idx, ((rgb, weight), cmyk) in enumerate(
        tqdm(zip(entries, cmyk_values), total=len(entries), desc="Analyzing colors")
    ):
        harmonies = (
            ColorHarmony.find_harmonies(rgb, engine=options.harmony_engine)
            if idx < HARMONY_LIMIT
            else {}
        )
        colors.append(
            ColorInfo(
                rgb=rgb,
                hex=ColorConverter.rgb_to_hex(rgb),
                cmyk=cmyk,
                weight=weight,
                oklch=color_spaces.normalize_oklch(oklch_values[rgb]),
                harmonies=harmonies,
                contrast=accessibility.contrast_report(rgb, dominant_color),
            )
        )

    return ImageInfo(
        filename=file_path.name,
        dimensions=dimensions,
        format=original_format,
        colors=colors,
        dominant_color=dominant_color,
        cmyk_profile=cmyk_record,
        input_profile=input_profile_record,
        sort_by=options.sort_by,
        run_configuration=options.run_configuration(effective_k),
    )


@dataclass(frozen=True)
class OutputChecksum:
    """SHA-256 digest of one output file.

    Attributes:
        path: Output file path.
        sha256: Lowercase SHA-256 hex digest of the file bytes.
    """

    path: Path
    sha256: str


@dataclass(frozen=True)
class BatchOutcome:
    """Outcome of one supported input in a batch run.

    Attributes:
        path: Input image path.
        status: Outcome status: 'succeeded', 'failed', or 'skipped'.
        reason: Failure reason or skip cause, if one applies.
        outputs: Output files and checksums produced by a successful outcome.
    """

    path: Path
    status: str
    reason: str | None = None
    outputs: tuple[OutputChecksum, ...] = ()


@dataclass
class BatchResult:
    """Summary of a batch_process run.

    Attributes:
        total: Number of supported image files found.
        succeeded: Number of files analyzed and written.
        failed: File paths for which analysis or saving failed.
        skipped: Number of supported files not completed after fail-fast or
            interruption.
        outcomes: Structured outcome of every supported input.
        manifest_path: Path to the JSON run manifest, after it is written.
    """

    total: int
    succeeded: int
    failed: tuple[Path, ...] = ()
    skipped: int = 0
    outcomes: tuple[BatchOutcome, ...] = ()
    manifest_path: Path | None = None


def _validate_batch_output_format(output_format: str) -> None:
    """Validate the file-based formats supported by batch processing."""
    if output_format == "dataframe":
        raise ValueError(
            "output_format='dataframe' is only supported by save_analysis; "
            "use 'json' for batch processing"
        )
    if output_format not in exporters.VALID_OUTPUT_FORMATS:
        raise ValueError(
            f"output_format must be one of {{'txt', 'json', 'css'}}, got {output_format!r}"
        )


def _failed_batch_outcome(file_path: Path, stage: str, error: Exception) -> BatchOutcome:
    """Log and return one failed input outcome."""
    reason = f"{stage} failed: {error}"
    logger.error(f"{file_path}: {reason}")
    return BatchOutcome(file_path, "failed", reason)


def _finish_batch(
    inputs: list[Path],
    outcomes: list[BatchOutcome],
    input_dir: Path,
    output_dir: Path,
    options: _AnalysisOptions,
) -> BatchResult:
    """Summarize outcomes and write the batch manifest."""
    result = BatchResult(
        total=len(inputs),
        succeeded=sum(outcome.status == "succeeded" for outcome in outcomes),
        failed=tuple(outcome.path for outcome in outcomes if outcome.status == "failed"),
        skipped=sum(outcome.status == "skipped" for outcome in outcomes),
        outcomes=tuple(outcomes),
    )
    result.manifest_path = batch_manifest.write_batch_manifest(
        output_dir, input_dir, result, options.manifest_dict()
    )
    if result.failed:
        logger.warning(
            f"{len(result.failed)} of {result.total} files failed: "
            f"{', '.join(str(path) for path in result.failed)}"
        )
    return result


class ImageAnalyzer:
    """Main class for image analysis functionality.

    This class provides methods to analyze colors in images, including
    extracting color information, calculating harmonies, and saving
    analysis results.

    Attributes:
        SUPPORTED_FORMATS: Set of supported image file extensions

    Example:
        analyzer = ImageAnalyzer()
        image_info = analyzer.analyze_image('photo.jpg', sort_by='hue')
        analyzer.save_analysis('output/', image_info)
    """

    SUPPORTED_FORMATS = {".png", ".jpg", ".jpeg", ".tiff", ".webp", ".psd"}

    def analyze_image(
        self,
        file_path: str | Path,
        sort_by: str = "frequency",
        max_colors: int | str = "auto",
        extractor: str = "perceptual",
        harmony_engine: str = "oklch",
        cmyk_profile: str | Path | None = None,
        cmyk_method: str = "icc",
        input_profile: str | Path | None = None,
        _raise_errors: bool = False,
    ) -> ImageInfo | None:
        """Analyze colors in an image file.

        Args:
            file_path: Path to the image file
            sort_by: Sorting criterion for colors. 'frequency' (default) sorts
                by weight descending, 'hue' by OkLCh hue ascending,
                'saturation' by OkLCh chroma descending, and 'brightness' by
                OkLCh lightness descending. Achromatic colors have hue zero.
            max_colors: Palette size control. 'auto' (default) analyzes every
                unique visible color when there are at most 256, and otherwise
                reduces to a bounded 32-color palette. An integer N (1-256)
                always reduces to at most N colors; 0 disables palette
                reduction entirely (unbounded output).
            extractor: Palette extraction engine. 'perceptual' (default)
                clusters colors with deterministic k-means++ in OKLab and
                merges near-duplicates at CIEDE2000 2.2; reported weights
                are cluster coverage of the visible pixels. 'legacy'
                reproduces the v1 pipeline (exact frequency counting with
                median-cut quantization for palette reduction).
            harmony_engine: Harmony engine passed to ColorHarmony:
                'oklch' (default) or 'hsv_legacy'.
            cmyk_profile: Optional path to a custom CMYK ICC profile used
                for the CMYK values; defaults to the bundled FOGRA39
                profile (ISO Coated v2). The ImageInfo records a provenance
                record for the bundled profile or custom profile basename
                with its SHA-256 digest, or for the device-naive formula
                when no profile is used.
            cmyk_method: CMYK conversion method passed to ColorConverter:
                'icc' (default) or 'device_naive' (the v1 formula).
            input_profile: Optional path to a source ICC profile. It overrides
                an embedded profile. Untagged CMYK images use the bundled
                FOGRA39 profile; other untagged images are assumed to be sRGB.
            _raise_errors: Internal flag used by batch processing to retain
                per-file exception details.

        Returns:
            ImageInfo object containing analysis results, or None if analysis
            fails. Weights are percentages of the visible (non-transparent)
            pixels. A fully transparent image yields an ImageInfo with an
            empty colors list and dominant_color=None.

        Raises:
            ValueError: If sort_by is not a recognized sort option, if
                max_colors is neither 'auto' nor an integer in 0-256, if
                extractor is not 'perceptual' or 'legacy', if
                harmony_engine is not 'oklch' or 'hsv_legacy', if
                cmyk_method is not 'icc' or 'device_naive', or if a custom
                cmyk_profile cannot build an sRGB to CMYK transform.
            OSError: If a custom cmyk_profile or input_profile path cannot
                be opened or parsed.
            RuntimeError: If managed ingestion or ICC CMYK conversion
                requires unavailable LittleCMS support.
        """
        options = _AnalysisOptions(
            sort_by=sort_by,
            max_colors=max_colors,
            extractor=extractor,
            harmony_engine=harmony_engine,
            cmyk_profile=cmyk_profile,
            cmyk_method=cmyk_method,
            input_profile=input_profile,
        )
        options.validate()
        file_path = Path(file_path)
        opened = _open_analysis_image(file_path, input_profile, _raise_errors)
        if opened is None:
            return None
        image, input_profile_record, original_format, dimensions = opened
        entries, effective_k = _extract_entries(image, file_path, options)
        return _build_image_info(
            file_path,
            dimensions,
            original_format,
            input_profile_record,
            entries,
            effective_k,
            options,
        )

    def save_analysis(
        self,
        output_dir: str | Path,
        image_info: ImageInfo,
        sort_by: str | None = None,
        output_format: str = "txt",
        input_base: Path | None = None,
        file_path: Path | None = None,
        _output_checksums: dict[Path, str] | None = None,
    ) -> Optional["pd.DataFrame"]:
        """Save analysis results to a file or return a DataFrame.

        Args:
            output_dir: Root directory where analysis files will be saved.
                Unused when output_format is 'dataframe'; no files are written.
            image_info: ImageInfo object containing analysis results.
            sort_by: The sorting criterion recorded in the output. Defaults
                to the criterion stored in image_info.sort_by.
            output_format: Output format - 'txt' (default), 'json', 'css', or
                'dataframe'. 'css' emits three files: a CSS custom-properties
                stylesheet, a W3C Design Token JSON file, and a Tailwind CSS v4
                @theme file. 'dataframe' returns a pandas DataFrame with one
                row per color and writes no files.
            input_base: Base input directory used to mirror subdirectory
                structure inside output_dir for batch processing.
            file_path: Original file path; used with input_base to compute
                the relative subdirectory for output.

            _output_checksums: Internal mapping populated with output SHA-256
                digests for batch manifests.

        Returns:
            A pandas DataFrame for output_format='dataframe'; otherwise None.

        Raises:
            ValueError: If output_format is not recognized or sort_by is not
                a supported sort option.
            ImportError: If output_format='dataframe' and pandas is not
                installed.
        """
        return exporters.save_analysis(
            output_dir,
            image_info,
            sort_by=sort_by,
            output_format=output_format,
            input_base=input_base,
            file_path=file_path,
            _output_checksums=_output_checksums,
        )

    def _process_batch_file(
        self,
        file_path: Path,
        input_dir: Path,
        output_dir: Path,
        options: _AnalysisOptions,
    ) -> BatchOutcome:
        """Analyze and save one input, returning its structured outcome."""
        logger.info(f"Processing {file_path}...")
        try:
            image_info = self.analyze_image(
                file_path,
                sort_by=options.sort_by,
                max_colors=options.max_colors,
                extractor=options.extractor,
                harmony_engine=options.harmony_engine,
                cmyk_profile=options.cmyk_profile,
                cmyk_method=options.cmyk_method,
                input_profile=options.input_profile,
                _raise_errors=True,
            )
        except InputProfileError:
            raise
        except (OSError, ValueError, RuntimeError, Image.DecompressionBombError) as exc:
            return _failed_batch_outcome(file_path, "analysis", exc)
        if image_info is None:
            return _failed_batch_outcome(file_path, "analysis", RuntimeError("no result returned"))

        output_checksums: dict[Path, str] = {}
        try:
            self.save_analysis(
                output_dir,
                image_info,
                sort_by=options.sort_by,
                output_format=options.output_format,
                input_base=input_dir,
                file_path=file_path,
                _output_checksums=output_checksums,
            )
        except OSError as exc:
            return _failed_batch_outcome(file_path, "save", exc)
        return BatchOutcome(
            file_path,
            "succeeded",
            outputs=tuple(
                OutputChecksum(path, digest) for path, digest in output_checksums.items()
            ),
        )

    def batch_process(
        self,
        input_dir: str | Path,
        output_dir: str | Path,
        sort_by: str = "frequency",
        max_colors: int | str = "auto",
        output_format: str = "txt",
        extractor: str = "perceptual",
        harmony_engine: str = "oklch",
        cmyk_profile: str | Path | None = None,
        cmyk_method: str = "icc",
        input_profile: str | Path | None = None,
        fail_fast: bool = False,
    ) -> BatchResult:
        """Process all supported images in a directory recursively.

        Args:
            input_dir: Directory containing images to process.
            output_dir: Root directory where analysis results and
                batch-manifest.json will be saved. Subdirectory structure from
                input_dir is mirrored for analysis results.
            sort_by: Sorting criterion for colors in each analysis.
            max_colors: Palette size control, as in analyze_image ('auto'
                default, integer 1-256, or 0 for no palette reduction).
            output_format: 'txt', 'json', or 'css'.
            extractor: Palette extraction engine, as in analyze_image.
            harmony_engine: Harmony engine, as in analyze_image.
            cmyk_profile: Optional path to a custom CMYK ICC profile.
            cmyk_method: CMYK conversion method, as in analyze_image.
            input_profile: Optional source ICC profile applied to every image,
                as in analyze_image.
            fail_fast: Stop after the first analysis or save failure. Remaining
                supported inputs are marked skipped.

        Returns:
            BatchResult with summary counts, per-input outcomes, and the run
            manifest path. Unsupported files are excluded from the input list.
            Without fail_fast, per-file failures do not stop the batch.

        Raises:
            ValueError: If output_format is 'dataframe', if output_format is
                not a supported format, or if any analysis option is invalid.
            FileNotFoundError: If input_dir does not exist.
            NotADirectoryError: If input_dir is not a directory.
            OSError: If the run manifest cannot be written.
            KeyboardInterrupt: If processing is interrupted. A manifest is
                written with uncompleted inputs marked skipped before re-raising.
        """
        options = _AnalysisOptions(
            sort_by=sort_by,
            max_colors=max_colors,
            extractor=extractor,
            harmony_engine=harmony_engine,
            cmyk_profile=cmyk_profile,
            cmyk_method=cmyk_method,
            input_profile=input_profile,
            output_format=output_format,
            fail_fast=fail_fast,
        )
        _validate_batch_output_format(options.output_format)
        options.validate()
        input_dir = Path(input_dir)
        output_dir = Path(output_dir)
        if not input_dir.exists():
            raise FileNotFoundError(f"Input directory does not exist: {input_dir}")
        if not input_dir.is_dir():
            raise NotADirectoryError(f"Input path is not a directory: {input_dir}")

        inputs = [
            path
            for path in sorted(input_dir.rglob("*"))
            if path.suffix.lower() in self.SUPPORTED_FORMATS and path.is_file()
        ]
        outcomes: list[BatchOutcome] = []
        try:
            for index, file_path in enumerate(tqdm(inputs, desc="Processing files")):
                outcome = self._process_batch_file(file_path, input_dir, output_dir, options)
                outcomes.append(outcome)
                if outcome.status == "failed" and options.fail_fast:
                    outcomes.extend(
                        BatchOutcome(path, "skipped", "not attempted after fail-fast")
                        for path in inputs[index + 1 :]
                    )
                    break
        except KeyboardInterrupt:
            completed = {outcome.path for outcome in outcomes}
            outcomes.extend(
                BatchOutcome(path, "skipped", "batch interrupted before completion")
                for path in inputs
                if path not in completed
            )
            try:
                _finish_batch(inputs, outcomes, input_dir, output_dir, options)
            except OSError as exc:
                logger.error(f"Failed to write interrupted batch manifest: {exc}")
            raise

        return _finish_batch(inputs, outcomes, input_dir, output_dir, options)
