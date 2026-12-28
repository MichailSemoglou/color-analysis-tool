"""Core image analysis pipeline and backward-compatible imports."""

import logging
import math
import re
import threading
import time
import warnings
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Optional, cast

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
    _apply_alpha_policy,
    _count_visible_rgb,
    _quantize_preserving_alpha,
    _unique_visible_exceeds,
)
from .harmonics import ColorHarmony
from .io import exporters
from .io import manifest as batch_manifest
from .provenance import ProfileRecord, TruncationRecord

__all__ = [
    "ANALYSIS_COLOR_LIMIT",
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
    "VALID_ALPHA_POLICIES",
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
    "ImageLimitError",
    "ProfileRecord",
    "RunConfiguration",
    "TruncationRecord",
]

logger = logging.getLogger(__name__)


class ImageLimitError(OSError):
    """Raised when an image exceeds the effective pixel limit.

    The message reports the available pixel count, the effective limit,
    the source of that limit, and a concrete next step.
    """


# Pillow reads only the image header during Image.open and may emit a
# process-global DecompressionBombWarning for images in its warning band.
# Suppressing that warning is process-wide, so it is serialized with this
# lock among package calls; MAX_IMAGE_PIXELS is never modified. The same
# lock and suppression guard the decode and conversion only when
# allow_large_images accepts a warning-band image, because Pillow rechecks
# its global pixel limit while decoding some formats (TIFF, GIF seek paths,
# and MPO). All other decoding and conversion happen outside the lock and
# warning window so long image work does not block concurrent analyses.
_IMAGE_OPEN_LOCK = threading.Lock()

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

# Alpha handling policies: raw RGB for visible pixels (default) or
# compositing nonzero-alpha pixels over a declared background
VALID_ALPHA_POLICIES = {"visible", "composite"}

# Lowercase #rrggbb hex required for the composite background
_BACKGROUND_HEX_PATTERN = re.compile(r"^#[0-9a-f]{6}$")

# Pillow's DecompressionBombError message includes the pixel count and the
# exceeded limit; parsing lets the translated error report the actual size.
_PILLOW_SIZE_PATTERN = re.compile(r"Image size \((\d+) pixels\)")
_PILLOW_LIMIT_PATTERN = re.compile(r"exceeds limit of (\d+) pixels")

# WebP canvas dimensions are stored in the first 30 bytes of the RIFF
# container: VP8 and VP8X need all 30 bytes and VP8L needs 25.
_WEBP_HEADER_BYTES = 30

# Number of top colors for which harmonies are computed
HARMONY_LIMIT = 50

# Analysis-time cap for unbounded palettes (max_colors=0): only the most
# frequent colors are enriched, bounding per-color CMYK, OkLCh, contrast,
# and harmony work. Matches the clustering working-set cap.
ANALYSIS_COLOR_LIMIT = 4096

# Automatic palette bounds used when max_colors="auto": analyze every unique
# visible color up to the threshold; beyond it, reduce to the palette size
# (clustering under the perceptual extractor, quantization under legacy)
AUTO_PALETTE_THRESHOLD = 256
AUTO_PALETTE_SIZE = 32


def _normalize_background(background: str | None) -> str | None:
    """Normalize an optional background color to lowercase #rrggbb.

    Args:
        background: Hex color string accepted by
            ColorConverter.hex_to_rgb, or None.

    Returns:
        None when background is None, otherwise lowercase #rrggbb.

    Raises:
        ValueError: If background is not a string or not a valid 3- or
            6-digit hex color.
    """
    if background is None:
        return None
    try:
        rgb = ColorConverter.hex_to_rgb(background)
    except ValueError as exc:
        raise ValueError(f"background: {exc}") from exc
    return ColorConverter.rgb_to_hex(rgb)


def _validate_alpha_options(alpha_policy: str, background: str | None) -> str | None:
    """Validate the alpha policy combination and normalize the background.

    Args:
        alpha_policy: Alpha handling policy.
        background: Optional background hex color.

    Returns:
        None for the 'visible' policy, otherwise lowercase #rrggbb.

    Raises:
        ValueError: If alpha_policy is not a string or is unknown, if
            'composite' omits background, if 'visible' sets background, or
            if background is not a valid hex color string.
    """
    if not isinstance(alpha_policy, str) or alpha_policy not in VALID_ALPHA_POLICIES:
        raise ValueError(
            f"alpha_policy must be one of {VALID_ALPHA_POLICIES}, got {alpha_policy!r}"
        )
    if alpha_policy == "composite" and background is None:
        raise ValueError("background is required when alpha_policy is 'composite'")
    if alpha_policy == "visible" and background is not None:
        raise ValueError("background is not allowed when alpha_policy is 'visible'")
    return _normalize_background(background)


def _validate_positive_int(value: object, name: str) -> None:
    """Reject non-integer or non-positive resource budget values.

    Args:
        value: Budget value to check.
        name: Option name used in the error message.

    Raises:
        ValueError: If value is a bool, not an int, or less than 1.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer, got {value!r}")


def _validate_time_budget(value: object) -> None:
    """Reject non-numeric, non-finite, non-positive, or overflowing time budgets.

    Args:
        value: Time budget in seconds to check.

    Raises:
        ValueError: If value is a bool, not an int or float, not finite or
            positive, or not representable as a finite float.
    """
    message = f"time_budget_seconds must be a positive finite number, got {value!r}"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(message)
    try:
        seconds = float(value)
    except OverflowError as exc:
        raise ValueError(message) from exc
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(message)


def _validate_allow_large_images(value: object) -> None:
    """Reject non-boolean allow_large_images values.

    Args:
        value: Option value to check.

    Raises:
        ValueError: If value is not a bool.
    """
    if not isinstance(value, bool):
        raise ValueError(f"allow_large_images must be a boolean, got {value!r}")


def _validate_analysis_options(
    sort_by: str,
    max_colors: int | str,
    extractor: str,
    harmony_engine: str,
    cmyk_method: str,
    alpha_policy: str = "visible",
    background: str | None = None,
    max_pixels: int | None = None,
    max_memory_mb: int | None = None,
    time_budget_seconds: float | None = None,
    allow_large_images: bool = False,
) -> str | None:
    """Validate analysis options shared by analyze_image and batch_process.

    Returns:
        None for the 'visible' alpha policy, otherwise the normalized
        lowercase #rrggbb background.

    Raises:
        ValueError: If any option is outside its documented contract.
    """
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
    if max_pixels is not None:
        _validate_positive_int(max_pixels, "max_pixels")
    if max_memory_mb is not None:
        _validate_positive_int(max_memory_mb, "max_memory_mb")
    if time_budget_seconds is not None:
        _validate_time_budget(time_budget_seconds)
    _validate_allow_large_images(allow_large_images)
    return _validate_alpha_options(alpha_policy, background)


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
        alpha_policy: Alpha handling policy ('visible' or 'composite').
        background: Normalized lowercase #rrggbb background color for the
            'composite' policy, or None for the 'visible' policy.
        max_pixels: Maximum image pixel count allowed per analysis, or None.
        max_memory_mb: Decoded-image memory budget in MiB, or None. Under
            alpha_policy='composite', temporary full-size RGBA and alpha
            buffers can raise peak memory to roughly three times the decoded
            image size.
        time_budget_seconds: Cooperative wall-clock analysis time budget in
            seconds, or None; checked at phase boundaries.
        analysis_truncation: Analysis-time color cap record, or None when
            no cap applied.
        allow_large_images: Whether images in Pillow's warning band up to
            twice its default pixel limit were allowed.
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
    alpha_policy: str = "visible"
    background: str | None = None
    max_pixels: int | None = None
    max_memory_mb: int | None = None
    time_budget_seconds: float | None = None
    analysis_truncation: TruncationRecord | None = None
    allow_large_images: bool = False

    def __post_init__(self) -> None:
        """Reject configuration values outside the public contract.

        Raises:
            ValueError: If alpha_policy is not 'visible' or 'composite', if
                'composite' lacks a lowercase #rrggbb background, if
                'visible' sets a background, if max_pixels or max_memory_mb
                is not a positive integer, if time_budget_seconds is not a
                positive finite number, if analysis_truncation is not a
                TruncationRecord or None, or if allow_large_images is not a
                boolean.
        """
        if not isinstance(self.alpha_policy, str) or self.alpha_policy not in VALID_ALPHA_POLICIES:
            raise ValueError(
                f"alpha_policy must be 'visible' or 'composite', got {self.alpha_policy!r}"
            )
        if self.alpha_policy == "composite":
            if (
                not isinstance(self.background, str)
                or _BACKGROUND_HEX_PATTERN.fullmatch(self.background) is None
            ):
                raise ValueError(
                    "background must be a lowercase #rrggbb hex color when "
                    f"alpha_policy is 'composite', got {self.background!r}"
                )
        elif self.background is not None:
            raise ValueError("background must be None when alpha_policy is 'visible'")
        if self.max_pixels is not None:
            _validate_positive_int(self.max_pixels, "max_pixels")
        if self.max_memory_mb is not None:
            _validate_positive_int(self.max_memory_mb, "max_memory_mb")
        if self.time_budget_seconds is not None:
            _validate_time_budget(self.time_budget_seconds)
        if self.analysis_truncation is not None and not isinstance(
            self.analysis_truncation, TruncationRecord
        ):
            raise ValueError(
                "analysis_truncation must be a TruncationRecord or None, "
                f"got {self.analysis_truncation!r}"
            )
        _validate_allow_large_images(self.allow_large_images)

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
            "alpha_policy": self.alpha_policy,
            "background": self.background,
            "max_pixels": self.max_pixels,
            "max_memory_mb": self.max_memory_mb,
            "time_budget_seconds": self.time_budget_seconds,
            "analysis_truncation": (
                self.analysis_truncation.to_dict() if self.analysis_truncation is not None else None
            ),
            "allow_large_images": self.allow_large_images,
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
    alpha_policy: str = "visible"
    background: str | None = None
    max_pixels: int | None = None
    max_memory_mb: int | None = None
    time_budget_seconds: float | None = None
    allow_large_images: bool = False

    def validate(self) -> str | None:
        """Validate the shared analysis selectors.

        Returns:
            None for the 'visible' alpha policy, otherwise the normalized
            lowercase #rrggbb background.
        """
        return _validate_analysis_options(
            sort_by=self.sort_by,
            max_colors=self.max_colors,
            extractor=self.extractor,
            harmony_engine=self.harmony_engine,
            cmyk_method=self.cmyk_method,
            alpha_policy=self.alpha_policy,
            background=self.background,
            max_pixels=self.max_pixels,
            max_memory_mb=self.max_memory_mb,
            time_budget_seconds=self.time_budget_seconds,
            allow_large_images=self.allow_large_images,
        )

    def run_configuration(
        self,
        effective_k: int | None,
        analysis_truncation: TruncationRecord | None = None,
    ) -> RunConfiguration:
        """Return the public provenance record for one analysis."""
        return RunConfiguration(
            extractor=self.extractor,
            harmony_engine=self.harmony_engine,
            cmyk_method=self.cmyk_method,
            max_colors=self.max_colors,
            k=effective_k,
            sort_order=self.sort_by,
            alpha_policy=self.alpha_policy,
            background=self.background,
            max_pixels=self.max_pixels,
            max_memory_mb=self.max_memory_mb,
            time_budget_seconds=self.time_budget_seconds,
            analysis_truncation=analysis_truncation,
            allow_large_images=self.allow_large_images,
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
            "alpha_policy": self.alpha_policy,
            "background": self.background,
            "max_pixels": self.max_pixels,
            "max_memory_mb": self.max_memory_mb,
            "time_budget_seconds": self.time_budget_seconds,
            "allow_large_images": self.allow_large_images,
        }


_PixelLimitKind = Literal["pillow_default", "pillow_hard", "max_pixels", "max_memory_mb"]

# Lower priority values win ties in _effective_pixel_limit: explicit budgets
# precede Pillow's ceiling, and max_pixels precedes max_memory_mb.
_PIXEL_LIMIT_PRIORITY: dict[_PixelLimitKind, int] = {
    "max_pixels": 0,
    "max_memory_mb": 1,
    "pillow_default": 2,
    "pillow_hard": 2,
}


@dataclass(frozen=True)
class _PixelLimit:
    """Effective pixel limit and the configuration source that set it.

    Attributes:
        limit: Maximum allowed pixel count.
        source: Human-readable source that established the limit.
        kind: Limit kind: 'pillow_default', 'pillow_hard', 'max_pixels',
            or 'max_memory_mb'.
        pillow_default_limit: Pillow's active default pixel limit when
            allow_large_images is False, recorded on explicit budgets so
            error guidance can mention --allow-large-images for images in
            Pillow's warning band. None when the budget is not explicit,
            allow_large_images is True, or Pillow's ceiling is disabled.
    """

    limit: int
    source: str
    kind: _PixelLimitKind
    pillow_default_limit: int | None = None


def _effective_pixel_limit(
    max_pixels: int | None,
    max_memory_mb: int | None,
    allow_large_images: bool = False,
) -> _PixelLimit | None:
    """Return the effective pixel limit and the source that set it.

    Candidates are an explicit max_pixels budget, the pixel cap derived
    from max_memory_mb at four bytes per pixel, and Pillow's pixel ceiling.
    The ceiling is Image.MAX_IMAGE_PIXELS when allow_large_images is False
    and twice that value when it is True; a None MAX_IMAGE_PIXELS disables
    the ceiling. The smallest limit wins; ties are broken by source
    priority: max_pixels, then max_memory_mb, then Pillow's ceiling, so
    the error message names a budget the caller can raise. Explicit
    budgets also record Pillow's active default ceiling when
    allow_large_images is False so guidance can mention
    --allow-large-images for images in the warning band.

    Args:
        max_pixels: Optional maximum image pixel count.
        max_memory_mb: Optional decoded-image memory budget in MiB. Under
            the composite alpha policy, temporary full-size RGBA and alpha
            buffers can raise peak memory to roughly three times the decoded
            image size.
        allow_large_images: Whether images in Pillow's warning band up to
            twice its default pixel limit are allowed.

    Returns:
        The winning limit record, or None when Pillow's check is disabled
        and no explicit budget is set.
    """
    base = Image.MAX_IMAGE_PIXELS
    explicit_pillow_default = None if allow_large_images else base
    candidates: list[_PixelLimit] = []
    if max_pixels is not None:
        candidates.append(
            _PixelLimit(
                limit=max_pixels,
                source="--max-pixels",
                kind="max_pixels",
                pillow_default_limit=explicit_pillow_default,
            )
        )
    if max_memory_mb is not None:
        derived = max_memory_mb * 1024 * 1024 // 4
        candidates.append(
            _PixelLimit(
                limit=derived,
                source=(
                    f"--max-memory-mb {max_memory_mb} MB "
                    f"(derived {derived} pixels at 4 bytes per pixel)"
                ),
                kind="max_memory_mb",
                pillow_default_limit=explicit_pillow_default,
            )
        )
    if base is not None:
        if allow_large_images:
            candidates.append(
                _PixelLimit(
                    limit=2 * base,
                    source="Pillow's hard limit, twice its default limit",
                    kind="pillow_hard",
                )
            )
        else:
            candidates.append(
                _PixelLimit(
                    limit=base,
                    source="Pillow's default pixel limit",
                    kind="pillow_default",
                )
            )
    return min(
        candidates,
        key=lambda candidate: (candidate.limit, _PIXEL_LIMIT_PRIORITY[candidate.kind]),
        default=None,
    )


def _pixel_count_prefix(pixels: int | None, limit: int) -> str:
    """Return the opening clause naming the pixel count and effective limit.

    Args:
        pixels: Image pixel count, or None when unavailable.
        limit: Effective pixel limit.

    Returns:
        Opening error clause with or without the actual pixel count.
    """
    if pixels is None:
        return f"Image exceeds the effective limit of {limit} pixels"
    return f"Image has {pixels} pixels, exceeding the effective limit of {limit} pixels"


def _budget_option(kind: str) -> str:
    """Return the CLI budget flag for an explicit pixel limit kind.

    Args:
        kind: Pixel limit kind from _PixelLimit.

    Returns:
        CLI flag naming the explicit budget.

    Raises:
        ValueError: If kind is not an explicit budget kind.
    """
    if kind == "max_pixels":
        return "--max-pixels"
    if kind == "max_memory_mb":
        return "--max-memory-mb"
    raise ValueError(f"Unsupported pixel limit kind: {kind}")


def _image_limit_error(pixels: int | None, pixel_limit: _PixelLimit) -> ImageLimitError:
    """Build a clear resource-limit error for an oversized image.

    Args:
        pixels: Image pixel count, or None when Pillow's message did not
            include a parsable count.
        pixel_limit: Effective limit and its source.

    Returns:
        ImageLimitError naming the pixel count, limit, source, and next step.
        Explicit budgets include --allow-large-images guidance only when
        Pillow's default ceiling applies and the image is in its warning band.
    """
    actual = _pixel_count_prefix(pixels, pixel_limit.limit)
    limit = pixel_limit.limit
    if pixel_limit.kind == "pillow_default":
        next_step = (
            "Downscale the image, or pass --allow-large-images to accept images in "
            f"Pillow's warning band up to {2 * limit} pixels (twice the default limit)."
        )
    elif pixel_limit.kind == "pillow_hard":
        next_step = "Downscale the image because Pillow rejects images above its hard limit."
    else:
        option = _budget_option(pixel_limit.kind)
        default_limit = pixel_limit.pillow_default_limit
        if (
            default_limit is not None
            and pixels is not None
            and default_limit < pixels <= 2 * default_limit
        ):
            next_step = (
                f"Downscale the image, or raise the {option} budget and pass "
                "--allow-large-images to accept images in Pillow's warning band up to "
                f"{2 * default_limit} pixels (twice the default limit)."
            )
        else:
            next_step = f"Downscale the image or raise the {option} budget."
    return ImageLimitError(f"{actual} ({pixel_limit.source}). {next_step}")


def _hard_threshold_error(
    pixels: int | None,
    default_limit: int,
    hard_limit: int,
) -> ImageLimitError:
    """Build a hard-threshold error when Pillow's default limit is effective.

    Args:
        pixels: Image pixel count, or None when unavailable.
        default_limit: Pillow's active default pixel limit.
        hard_limit: Pillow's hard pixel limit, twice the default.

    Returns:
        ImageLimitError naming the default effective limit, hard limit, and
        downscale guidance.
    """
    actual = _pixel_count_prefix(pixels, default_limit)
    return ImageLimitError(
        f"{actual} (Pillow's default pixel limit). "
        f"Pillow's hard limit is {hard_limit} pixels (twice its default limit). "
        "Downscale the image because Pillow rejects images above its hard limit."
    )


def _explicit_budget_hard_limit_error(
    pixels: int | None,
    pixel_limit: _PixelLimit,
    hard_limit: int | None,
) -> ImageLimitError:
    """Build a hard-threshold error when an explicit budget is effective.

    Args:
        pixels: Image pixel count, or None when unavailable.
        pixel_limit: Effective explicit budget and its source.
        hard_limit: Parsed Pillow hard limit, or None when unavailable.

    Returns:
        ImageLimitError naming the explicit budget, Pillow's hard limit when
        known, and downscale guidance. A budget at or above the hard limit
        receives downscale-only guidance because raising it cannot help.
    """
    actual = _pixel_count_prefix(pixels, pixel_limit.limit)
    if hard_limit is not None and pixel_limit.limit >= hard_limit:
        return ImageLimitError(
            f"{actual} ({pixel_limit.source}). "
            f"Downscale the image because it exceeds Pillow's hard limit of {hard_limit} pixels."
        )
    option = _budget_option(pixel_limit.kind)
    hard_note = (
        f" Pillow's hard limit is {hard_limit} pixels (twice its default limit)."
        if hard_limit is not None
        else ""
    )
    return ImageLimitError(
        f"{actual} ({pixel_limit.source}).{hard_note} "
        f"Downscale the image or raise the {option} budget; images above Pillow's hard limit "
        "still require downscaling even if the budget is raised."
    )


def _generic_pillow_limit_error(pixels: int | None) -> ImageLimitError:
    """Build generic Pillow pixel-limit guidance without a parsed limit.

    Args:
        pixels: Image pixel count, or None when unavailable.

    Returns:
        ImageLimitError naming the pixel count when available and telling
        the caller to downscale.
    """
    if pixels is None:
        return ImageLimitError("Image exceeds Pillow's pixel limit; downscale the image.")
    return ImageLimitError(
        f"Image has {pixels} pixels, exceeding Pillow's pixel limit; downscale the image."
    )


def _translate_decompression_bomb_error(
    exc: Image.DecompressionBombError | Image.DecompressionBombWarning,
    pixel_limit: _PixelLimit | None,
) -> ImageLimitError:
    """Translate Pillow's decompression-bomb error or warning into ImageLimitError.

    Pillow raises DecompressionBombError above twice its configured pixel
    limit and emits DecompressionBombWarning in the warning band between
    that limit and twice the limit. The warning is raised as an exception
    only when warning filters treat it as an error or through a defensive
    escape path. Warnings use the warning-band guidance from the effective
    limit, including --allow-large-images for default and explicit budgets
    when Pillow's default ceiling applies; without an effective limit they
    keep generic limit guidance. Errors retain the explicit-budget and
    hard-threshold wording, with the pixel count and hard limit parsed from
    Pillow's message when available and safe fallbacks otherwise. Raw
    Pillow wording is replaced with the package's resource-limit message.

    Args:
        exc: Error or warning raised by Pillow.
        pixel_limit: Precomputed effective limit. Explicit budgets retain
            their source; Pillow ceilings select default or hard-threshold
            wording. None selects generic wording for warnings and
            message-derived limits for errors.

    Returns:
        ImageLimitError with a clear limit message.
    """
    message = str(exc)
    size_match = _PILLOW_SIZE_PATTERN.search(message)
    pixels = int(size_match.group(1)) if size_match is not None else None
    if isinstance(exc, Image.DecompressionBombWarning):
        if pixel_limit is not None:
            return _image_limit_error(pixels, pixel_limit)
        return _generic_pillow_limit_error(pixels)
    limit_match = _PILLOW_LIMIT_PATTERN.search(message)
    hard_limit = int(limit_match.group(1)) if limit_match is not None else None

    if pixel_limit is not None and pixel_limit.kind in {"max_pixels", "max_memory_mb"}:
        return _explicit_budget_hard_limit_error(pixels, pixel_limit, hard_limit)
    if pixel_limit is not None and pixel_limit.kind == "pillow_hard":
        return _image_limit_error(pixels, pixel_limit)
    if pixel_limit is not None:
        default_limit = pixel_limit.limit
    elif hard_limit is not None:
        default_limit = hard_limit // 2
    else:
        return _generic_pillow_limit_error(pixels)
    if hard_limit is None:
        hard_limit = 2 * default_limit
    return _hard_threshold_error(pixels, default_limit, hard_limit)


def _parse_webp_dimensions(header: bytes) -> tuple[int, int] | None:
    """Parse canvas dimensions from the leading bytes of a WebP RIFF file.

    Matches the canvas layout parsed by Pillow's WebPImagePlugin._get_size
    without importing Pillow private modules: the VP8 lossy, VP8X extended,
    and VP8L lossless chunk headers each encode the canvas width and height.
    Parsing the prefix lets an explicit pixel budget reject an oversized
    WebP before Image.open creates the decoder and allocates its canvas.

    Args:
        header: Leading file bytes. At least 16 bytes identify the RIFF
            container and chunk; VP8 and VP8X need 30 bytes and VP8L needs
            25 bytes for the dimensions.

    Returns:
        Canvas dimensions as (width, height), or None for short or non-WebP
        input, unknown chunks, bad signatures, or non-positive dimensions.
    """
    if len(header) < 16 or header[0:4] != b"RIFF" or header[8:12] != b"WEBP":
        return None
    chunk = header[12:16]
    if chunk == b"VP8 ":
        if len(header) < 30 or header[23:26] != b"\x9d\x01\x2a":
            return None
        width = int.from_bytes(header[26:28], "little") & 0x3FFF
        height = int.from_bytes(header[28:30], "little") & 0x3FFF
    elif chunk == b"VP8X":
        if len(header) < 30:
            return None
        width = int.from_bytes(header[24:27], "little") + 1
        height = int.from_bytes(header[27:30], "little") + 1
    elif chunk == b"VP8L":
        if len(header) < 25 or header[20] != 0x2F:
            return None
        bits = int.from_bytes(header[21:25], "little")
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
    else:
        return None
    if width <= 0 or height <= 0:
        return None
    return width, height


def _read_webp_dimensions(file_path: Path) -> tuple[int, int] | None:
    """Read a WebP header prefix from disk and parse its canvas dimensions.

    The file is opened in binary mode regardless of its extension because
    the RIFF magic bytes decide whether the header is WebP.

    Args:
        file_path: Path to the input image.

    Returns:
        Canvas dimensions as (width, height), or None when the prefix
        cannot be read or is not a WebP header. Unreadable files return
        None so Image.open reports the real file error.
    """
    try:
        with file_path.open("rb") as handle:
            header = handle.read(_WEBP_HEADER_BYTES)
    except OSError:
        return None
    return _parse_webp_dimensions(header)


def _check_webp_pre_open_limit(file_path: Path, pixel_limit: _PixelLimit | None) -> None:
    """Reject an oversized WebP from its RIFF header before Image.open.

    Pillow creates its WebP decoder and allocates the canvas during
    Image.open, before the post-open explicit size check runs. Parsing the
    canvas dimensions from the leading RIFF bytes lets the effective budget
    reject the file first. When Pillow's global ceiling is active and the
    canvas exceeds twice Pillow's default limit, this check defers to
    Image.open so Pillow raises DecompressionBombError and the existing
    hard-limit translation applies.

    Args:
        file_path: Path to the input image.
        pixel_limit: Effective pixel limit, or None to skip the check.

    Raises:
        ImageLimitError: If the parsed WebP canvas exceeds the effective
            limit and is not above Pillow's hard threshold.
    """
    if pixel_limit is None:
        return
    dimensions = _read_webp_dimensions(file_path)
    if dimensions is None:
        return
    pixels = dimensions[0] * dimensions[1]
    pillow_limit = Image.MAX_IMAGE_PIXELS
    # Pillow raises DecompressionBombError inside Image.open above twice
    # its default limit; defer so the existing hard-limit message is kept.
    above_pillow_hard_limit = pillow_limit is not None and pixels > 2 * pillow_limit
    if not above_pillow_hard_limit and pixels > pixel_limit.limit:
        raise _image_limit_error(pixels, pixel_limit)


def _open_image_header(file_path: Path) -> Image.Image:
    """Open an image lazily under the process-wide header-read guard.

    Warning filters are process-global, so the brief Image.open header read
    and its DecompressionBombWarning suppression are serialized with a
    module lock among package calls. Pillow's MAX_IMAGE_PIXELS is never
    modified. The lock and warning window cover the header read; when
    allow_large_images accepts a warning-band image, decode and conversion
    are separately guarded under the same lock and warning suppression in
    _open_analysis_image. Decoding and conversion for all other images run
    outside the lock and warning window so long work does not block other
    analyses or suppress unrelated warnings.
    """
    # Pillow checks its global pixel limit while reading the header. The
    # warning band is ignored here so the explicit size check in the caller
    # decides warning-band policy with the effective limit.
    with _IMAGE_OPEN_LOCK, warnings.catch_warnings():
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        return Image.open(file_path)


def _open_analysis_image(
    file_path: Path,
    input_profile: str | Path | None,
    raise_errors: bool,
    pixel_limit: _PixelLimit | None,
    allow_large_images: bool,
) -> tuple[Image.Image, ProfileRecord, str, tuple[int, int]] | None:
    """Open, size-check, and convert one image, retaining source metadata.

    Before Image.open, WebP canvas dimensions parsed from the RIFF header
    are checked against the effective limit so an oversized WebP fails
    before Pillow creates its decoder and allocates the canvas. Image.open
    then reads only the header lazily, and the pixel count from image.size
    is checked against the effective limit before any decode, convert, or
    alpha composition. When allow_large_images accepts a warning-band image,
    decode and conversion run under the same serialized lock and
    warning-suppression guard as the header read because Pillow rechecks its
    global pixel limit while decoding some formats (TIFF, GIF seek paths,
    and MPO). Decoding and conversion for all other images run outside the
    lock and warning window. Pillow's DecompressionBombError and
    DecompressionBombWarning are translated into ImageLimitError.
    """
    try:
        _check_webp_pre_open_limit(file_path, pixel_limit)
        image_source = _open_image_header(file_path)
        with image_source:
            original_format = image_source.format or "UNKNOWN"
            dimensions = image_source.size
            pixels = dimensions[0] * dimensions[1]
            if pixel_limit is not None and pixels > pixel_limit.limit:
                raise _image_limit_error(pixels, pixel_limit)
            pillow_limit = Image.MAX_IMAGE_PIXELS
            allowed_warning_band = (
                pillow_limit is not None and pixels > pillow_limit and allow_large_images
            )
            if not allowed_warning_band:
                image, input_profile_record = convert_image_to_srgb(image_source, input_profile)
            else:
                # Formats such as TIFF, GIF seek paths, and MPO recheck
                # Pillow's global limit during decode, so the opt-in warning
                # band needs suppression and the lock around decode too.
                with _IMAGE_OPEN_LOCK, warnings.catch_warnings():
                    warnings.simplefilter("ignore", Image.DecompressionBombWarning)
                    image, input_profile_record = convert_image_to_srgb(image_source, input_profile)
    except InputProfileError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        error = _translate_decompression_bomb_error(exc, pixel_limit)
        if raise_errors:
            raise error from exc
        logger.error(f"Error opening {file_path}: {error}")
        return None
    except (OSError, ValueError) as exc:
        if raise_errors:
            raise
        logger.error(f"Error opening {file_path}: {exc}")
        return None
    return image, input_profile_record, original_format, dimensions


def _analysis_entries(
    rgb_counts: dict[RGB, int],
    *,
    unbounded: bool,
) -> tuple[list[tuple[RGB, float]], TruncationRecord | None]:
    """Convert visible RGB counts to weighted entries for analysis.

    Unbounded runs with more unique colors than ANALYSIS_COLOR_LIMIT keep
    only the most frequent colors (ties broken by RGB tuple) so per-color
    enrichment stays bounded. Weights remain percentages of all visible
    pixels, including pixels of omitted colors.
    """
    visible_pixels = sum(rgb_counts.values())
    if not visible_pixels:
        return [], None
    truncation: TruncationRecord | None = None
    limited_counts = rgb_counts
    if unbounded and len(rgb_counts) > ANALYSIS_COLOR_LIMIT:
        ranked = sorted(rgb_counts.items(), key=lambda item: (-item[1], item[0]))
        limited_counts = dict(ranked[:ANALYSIS_COLOR_LIMIT])
        truncation = TruncationRecord(limit=ANALYSIS_COLOR_LIMIT, original_count=len(rgb_counts))
    entries = [
        (rgb, round(100 * count / visible_pixels, 2)) for rgb, count in limited_counts.items()
    ]
    return entries, truncation


def _extract_legacy_entries(
    image: Image.Image,
    file_path: Path,
    max_colors: int | str,
    deadline: float | None,
    budget_seconds: float | None,
) -> tuple[list[tuple[RGB, float]], TruncationRecord | None]:
    """Extract exact or median-cut entries with the legacy pipeline.

    The deadline is checked after visible-color counting.
    """
    if isinstance(max_colors, str):
        if _unique_visible_exceeds(image, AUTO_PALETTE_THRESHOLD):
            logger.info(
                f"{file_path}: more than {AUTO_PALETTE_THRESHOLD} unique "
                f"visible colors, quantizing to {AUTO_PALETTE_SIZE} (auto palette)"
            )
            image = _quantize_preserving_alpha(image, AUTO_PALETTE_SIZE)
    elif max_colors > 0:
        image = _quantize_preserving_alpha(image, max_colors)
    rgb_counts = _count_visible_rgb(image)
    _raise_if_budget_exceeded(file_path, deadline, budget_seconds)
    return _analysis_entries(rgb_counts, unbounded=max_colors == 0)


def _extract_perceptual_entries(
    image: Image.Image,
    max_colors: int | str,
    file_path: Path | None,
    deadline: float | None,
    budget_seconds: float | None,
) -> tuple[list[tuple[RGB, float]], int | None, TruncationRecord | None]:
    """Extract exact or clustered entries with the perceptual pipeline.

    The deadline is checked after visible-color counting and again after
    clustering when clustering runs.
    """
    rgb_counts = _count_visible_rgb(image)
    _raise_if_budget_exceeded(file_path, deadline, budget_seconds)
    if isinstance(max_colors, str):
        k = None if len(rgb_counts) <= AUTO_PALETTE_THRESHOLD else AUTO_PALETTE_SIZE
    elif max_colors == 0:
        k = None
    else:
        k = max_colors
    if k is None or len(rgb_counts) <= k:
        entries, truncation = _analysis_entries(rgb_counts, unbounded=k is None)
        return entries, None, truncation
    clusters = clustering.extract_palette(
        rgb_counts,
        k,
        seed=clustering.KMEANS_SEED,
        distance=color_spaces.DEFAULT_DISTANCE,
    )
    _raise_if_budget_exceeded(file_path, deadline, budget_seconds)
    return [(cluster.rgb, cluster.weight) for cluster in clusters], k, None


def _extract_entries(
    image: Image.Image,
    file_path: Path,
    options: _AnalysisOptions,
    deadline: float | None,
) -> tuple[list[tuple[RGB, float]], int | None, TruncationRecord | None]:
    """Extract palette entries with the selected engine, enforcing the deadline."""
    background_rgb = (
        ColorConverter.hex_to_rgb(cast(str, options.background))
        if options.alpha_policy == "composite"
        else None
    )
    image = _apply_alpha_policy(image, options.alpha_policy, background_rgb)
    if options.extractor == "legacy":
        entries, analysis_truncation = _extract_legacy_entries(
            image,
            file_path,
            options.max_colors,
            deadline=deadline,
            budget_seconds=options.time_budget_seconds,
        )
        return entries, None, analysis_truncation
    return _extract_perceptual_entries(
        image,
        options.max_colors,
        file_path=file_path,
        deadline=deadline,
        budget_seconds=options.time_budget_seconds,
    )


def _raise_if_budget_exceeded(
    file_path: Path | None,
    deadline: float | None,
    budget_seconds: float | None,
) -> None:
    """Raise TimeoutError when the wall-clock analysis deadline has passed.

    Cooperative checks run at phase boundaries; a single decode, counting,
    or clustering pass is not interrupted mid-step.

    Args:
        file_path: Image being analyzed, used in the error message.
        deadline: Monotonic deadline in seconds, or None when no time
            budget is set.
        budget_seconds: Configured budget in seconds for the message.

    Raises:
        TimeoutError: If a deadline is set and has already passed.
    """
    if deadline is not None and time.monotonic() > deadline:
        if budget_seconds == 1:
            budget_text = "1 second"
        else:
            budget_text = f"{budget_seconds} seconds"
        raise TimeoutError(f"Analysis of {file_path} exceeded the time budget of {budget_text}")


def _build_image_info(
    file_path: Path,
    dimensions: tuple[int, int],
    original_format: str,
    input_profile_record: ProfileRecord,
    entries: list[tuple[RGB, float]],
    effective_k: int | None,
    options: _AnalysisOptions,
    analysis_truncation: TruncationRecord | None,
    deadline: float | None,
) -> ImageInfo:
    """Enrich and assemble one analyzed image result, enforcing the time budget."""
    _raise_if_budget_exceeded(file_path, deadline, options.time_budget_seconds)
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
        _raise_if_budget_exceeded(file_path, deadline, options.time_budget_seconds)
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

    _raise_if_budget_exceeded(file_path, deadline, options.time_budget_seconds)
    return ImageInfo(
        filename=file_path.name,
        dimensions=dimensions,
        format=original_format,
        colors=colors,
        dominant_color=dominant_color,
        cmyk_profile=cmyk_record,
        input_profile=input_profile_record,
        sort_by=options.sort_by,
        run_configuration=options.run_configuration(effective_k, analysis_truncation),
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
        alpha_policy: str = "visible",
        background: str | None = None,
        max_pixels: int | None = None,
        max_memory_mb: int | None = None,
        time_budget_seconds: float | None = None,
        allow_large_images: bool = False,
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
                reduction entirely (unbounded output), capped at
                ANALYSIS_COLOR_LIMIT colors before enrichment.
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
            alpha_policy: Alpha handling policy. 'visible' (default) counts
                pixels with any nonzero alpha using their original RGB
                channels. 'composite' composites pixels with any nonzero
                alpha over background before palette weighting and WCAG/APCA
                contrast. Fully transparent pixels (alpha 0) are excluded in
                both policies.
            background: Background color used with alpha_policy='composite',
                as a 3- or 6-digit hex string with an optional leading '#'.
                Normalized to lowercase #rrggbb in recorded outputs. Must be
                omitted when alpha_policy='visible'.
            max_pixels: Optional maximum image width times height in pixels.
                Checked after the header read and before decoding, and for
                WebP from the RIFF header dimensions before Image.open
                creates the decoder. Pillow's pixel limit remains active
                and the smallest limit wins. Pillow's global limit is never
                modified.
            max_memory_mb: Optional approximate decoded-image memory budget in
                MiB, converted to a pixel cap at four bytes per pixel. Under
                alpha_policy='composite', temporary full-size RGBA and alpha
                buffers can raise peak memory to roughly three times the
                decoded image size. When both pixel budgets are set, the
                smaller limit applies.
            time_budget_seconds: Optional positive cooperative wall-clock
                budget in seconds. The deadline is checked at phase
                boundaries: after open and convert, after visible-color
                counting, before and after clustering, and before, during,
                and after per-color enrichment. A single decode, counting,
                or clustering pass cannot be interrupted mid-step.
            allow_large_images: Whether images in Pillow's warning band above
                its default pixel limit, up to twice that limit, are allowed.
                Defaults to False, which rejects warning-band images before
                decoding. When True, images above twice Pillow's default
                limit still fail. Explicit max_pixels and max_memory_mb
                budgets still apply.
            _raise_errors: Internal flag used by batch processing to retain
                per-file exception details.

        Returns:
            ImageInfo object containing analysis results, or None if analysis
            fails, including when an image exceeds the effective pixel limit,
            Pillow raises its decompression-bomb error, or the time budget is
            exceeded. Weights are percentages of the visible (non-transparent)
            pixels. A fully transparent image yields an ImageInfo with an
            empty colors list and dominant_color=None.

        Raises:
            ValueError: If sort_by is not a recognized sort option, if
                max_colors is neither 'auto' nor an integer in 0-256, if
                extractor is not 'perceptual' or 'legacy', if
                harmony_engine is not 'oklch' or 'hsv_legacy', if
                cmyk_method is not 'icc' or 'device_naive', if max_pixels or
                max_memory_mb is not a positive integer, if
                time_budget_seconds is not a positive finite number, if
                allow_large_images is not a boolean, if
                alpha_policy is not 'visible' or 'composite', if
                background is set with alpha_policy='visible', if
                alpha_policy='composite' omits background, if background is
                not a valid hex color string, or if a custom cmyk_profile
                cannot build an sRGB to CMYK transform.
            ImageLimitError: If _raise_errors is True and the image exceeds
                the effective pixel limit, including Pillow's hard threshold.
            TimeoutError: If _raise_errors is True and the time budget is
                exceeded.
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
            alpha_policy=alpha_policy,
            background=background,
            max_pixels=max_pixels,
            max_memory_mb=max_memory_mb,
            time_budget_seconds=time_budget_seconds,
            allow_large_images=allow_large_images,
        )
        normalized_background = options.validate()
        options = replace(options, background=normalized_background)
        file_path = Path(file_path)
        deadline = (
            time.monotonic() + options.time_budget_seconds
            if options.time_budget_seconds is not None
            else None
        )
        pixel_limit = _effective_pixel_limit(
            options.max_pixels, options.max_memory_mb, options.allow_large_images
        )
        try:
            opened = _open_analysis_image(
                file_path,
                input_profile,
                _raise_errors,
                pixel_limit=pixel_limit,
                allow_large_images=options.allow_large_images,
            )
            if opened is None:
                return None
            image, input_profile_record, original_format, dimensions = opened
            _raise_if_budget_exceeded(file_path, deadline, options.time_budget_seconds)
            entries, effective_k, analysis_truncation = _extract_entries(
                image, file_path, options, deadline=deadline
            )
            return _build_image_info(
                file_path,
                dimensions,
                original_format,
                input_profile_record,
                entries,
                effective_k,
                options,
                analysis_truncation,
                deadline,
            )
        except TimeoutError as exc:
            if _raise_errors:
                raise
            logger.error(str(exc))
            return None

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
                alpha_policy=options.alpha_policy,
                background=options.background,
                max_pixels=options.max_pixels,
                max_memory_mb=options.max_memory_mb,
                time_budget_seconds=options.time_budget_seconds,
                allow_large_images=options.allow_large_images,
                _raise_errors=True,
            )
        except InputProfileError:
            raise
        except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
            # analyze_image translates these when _raise_errors is true; keep
            # any escaping bomb error or warning free of raw Pillow wording.
            pixel_limit = _effective_pixel_limit(
                options.max_pixels, options.max_memory_mb, options.allow_large_images
            )
            error = _translate_decompression_bomb_error(exc, pixel_limit)
            return _failed_batch_outcome(file_path, "analysis", error)
        except (OSError, ValueError, RuntimeError) as exc:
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
        alpha_policy: str = "visible",
        background: str | None = None,
        max_pixels: int | None = None,
        max_memory_mb: int | None = None,
        time_budget_seconds: float | None = None,
        allow_large_images: bool = False,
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
            alpha_policy: Alpha handling policy, as in analyze_image.
            background: Background color for alpha_policy='composite', as in
                analyze_image.
            max_pixels: Optional maximum image pixel count per image, as in
                analyze_image.
            max_memory_mb: Optional decoded-image memory budget per image, as
                in analyze_image; alpha_policy='composite' temporarily
                allocates additional full-size RGBA and alpha buffers, so
                allow roughly three times the decoded image size.
            time_budget_seconds: Optional cooperative wall-clock budget per
                image, as in analyze_image.
            allow_large_images: Whether images in Pillow's warning band above
                its default pixel limit, up to twice that limit, are allowed,
                as in analyze_image.

        Returns:
            BatchResult with summary counts, per-input outcomes, and the run
            manifest path. Unsupported files are excluded from the input list.
            Without fail_fast, per-file failures do not stop the batch. Images
            rejected by pixel, memory, or time limits become failed outcomes
            with a clear reason while the batch continues.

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
            alpha_policy=alpha_policy,
            background=background,
            max_pixels=max_pixels,
            max_memory_mb=max_memory_mb,
            time_budget_seconds=time_budget_seconds,
            allow_large_images=allow_large_images,
        )
        _validate_batch_output_format(options.output_format)
        normalized_background = options.validate()
        options = replace(options, background=normalized_background)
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
