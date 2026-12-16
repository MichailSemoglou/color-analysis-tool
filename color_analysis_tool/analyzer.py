"""Core image analysis pipeline and backward-compatible imports."""

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Dict, List, Optional, Tuple, Union

from PIL import Image
from tqdm import tqdm

from . import accessibility, color_spaces
from .color_spaces.converter import (
    CMYK,
    DEFAULT_CMYK_PROFILE,
    DEFAULT_CMYK_PROFILE_NAME,
    DEVICE_NAIVE_CMYK_PROFILE_NAME,
    ColorConverter,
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
    "VALID_CMYK_METHODS",
    "VALID_EXTRACTORS",
    "VALID_SORT_OPTIONS",
    "BatchResult",
    "ColorConverter",
    "ColorHarmony",
    "ColorInfo",
    "ImageAnalyzer",
    "ImageInfo",
]

# Guard against decompression bomb attacks. This intentionally retains
# Pillow's default limit of ~179 MP rather than tightening it: the tool's
# archival and design audience routinely processes high-resolution scans in
# the 100-170 MP range, so a lower limit would reject legitimate input. The
# explicit assignment keeps the limit stable if Pillow's default ever changes.
Image.MAX_IMAGE_PIXELS = 178_956_970  # Pillow default, ~179 MP

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    import pandas as pd

RGBA = Tuple[int, int, int, int]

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
    max_colors: Union[int, str],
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
            f"harmony_engine must be one of {ColorHarmony.VALID_ENGINES}, "
            f"got {harmony_engine!r}"
        )
    if cmyk_method not in VALID_CMYK_METHODS:
        raise ValueError(
            f"cmyk_method must be one of {VALID_CMYK_METHODS}, " f"got {cmyk_method!r}"
        )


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
    harmonies: Dict[str, List[RGB]]
    contrast: Optional[accessibility.ContrastReport] = None


@dataclass
class ImageInfo:
    """Data class to store analysis results for an image.

    Attributes:
        filename: Name of the analyzed image file
        dimensions: Image dimensions as (width, height)
        format: Image file format (e.g., 'JPEG', 'PNG')
        colors: List of ColorInfo objects for all colors in the image
        dominant_color: RGB values of the highest-weight color
        cmyk_profile: Label of the ICC profile behind the CMYK values:
            defaults to the bundled FOGRA39 profile name, records the
            supplied path for a custom profile, or the device-naive label
            when no profile is used
        input_profile: Display name of the source ICC profile used during
            ingestion; defaults to the assumed sRGB working space
        sort_by: Sorting criterion used when the palette was analyzed
    """

    filename: str
    dimensions: Tuple[int, int]
    format: str
    colors: List[ColorInfo]
    dominant_color: Optional[RGB] = None
    cmyk_profile: str = DEFAULT_CMYK_PROFILE_NAME
    input_profile: str = "sRGB"
    sort_by: str = "frequency"


@dataclass
class BatchResult:
    """Summary of a batch_process run.

    Attributes:
        total: Number of supported image files found
        succeeded: Number of files analyzed and written
        failed: File paths skipped because analysis or saving failed
    """

    total: int
    succeeded: int
    failed: Tuple[Path, ...] = ()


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
        file_path: Union[str, Path],
        sort_by: str = "frequency",
        max_colors: Union[int, str] = "auto",
        extractor: str = "perceptual",
        harmony_engine: str = "oklch",
        cmyk_profile: Optional[Union[str, Path]] = None,
        cmyk_method: str = "icc",
        input_profile: Optional[Union[str, Path]] = None,
    ) -> Optional[ImageInfo]:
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
                profile (ISO Coated v2). The ImageInfo records the default
                profile name, the supplied path for a custom profile, or
                the device-naive label when no profile is used.
            cmyk_method: CMYK conversion method passed to ColorConverter:
                'icc' (default) or 'device_naive' (the v1 formula).
            input_profile: Optional path to a source ICC profile. It overrides
                an embedded profile. Untagged CMYK images use the bundled
                FOGRA39 profile; other untagged images are assumed to be sRGB.

        Returns:
            ImageInfo object containing analysis results, or None if analysis
            fails. Weights are percentages of the visible (non-transparent)
            pixels. A fully transparent image yields an ImageInfo with an
            empty colors list and dominant_color=None.

        Raises:
            ValueError: If sort_by is not a recognized sort option, if
                max_colors is neither 'auto' nor an integer in 0-256, if
                extractor is not 'perceptual' or 'legacy', if
                harmony_engine is not 'oklch' or 'hsv_legacy', or if
                cmyk_method is not 'icc' or 'device_naive'.
            OSError: If a custom cmyk_profile or input_profile path cannot
                be opened.
            RuntimeError: If managed ingestion requires unavailable LittleCMS
                support.
        """
        _validate_analysis_options(
            sort_by=sort_by,
            max_colors=max_colors,
            extractor=extractor,
            harmony_engine=harmony_engine,
            cmyk_method=cmyk_method,
        )

        file_path = Path(file_path)
        try:
            with Image.open(file_path) as img:
                original_format = img.format or "UNKNOWN"
                dimensions = img.size
                image, input_profile_name = convert_image_to_srgb(img, input_profile)

        except InputProfileError:
            raise
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            logger.error(f"Error opening {file_path}: {exc}")
            return None

        if extractor == "legacy":
            # v1 pipeline: exact counting, median-cut palette reduction.
            # The bounded probe avoids building a full Counter over a
            # high-color image before the threshold decision
            if isinstance(max_colors, str):  # "auto", validated above
                if _unique_visible_exceeds(image, AUTO_PALETTE_THRESHOLD):
                    logger.info(
                        f"{file_path}: more than {AUTO_PALETTE_THRESHOLD} unique "
                        f"visible colors, quantizing to {AUTO_PALETTE_SIZE} (auto palette)"
                    )
                    image = _quantize_preserving_alpha(image, AUTO_PALETTE_SIZE)
            elif max_colors > 0:
                image = _quantize_preserving_alpha(image, max_colors)
            rgb_counts = _count_visible_rgb(image)
            visible_pixels = sum(rgb_counts.values())
            entries: List[Tuple[RGB, float]] = [
                (rgb, round(100 * count / visible_pixels, 2) if visible_pixels else 0.0)
                for rgb, count in rgb_counts.items()
            ]
        else:
            # Perceptual pipeline: k-means++ in OKLab with coverage weights
            rgb_counts = _count_visible_rgb(image)
            visible_pixels = sum(rgb_counts.values())
            if isinstance(max_colors, str):
                k: Optional[int] = (
                    None if len(rgb_counts) <= AUTO_PALETTE_THRESHOLD else AUTO_PALETTE_SIZE
                )
            elif max_colors == 0:
                k = None
            else:
                k = max_colors
            if k is None or len(rgb_counts) <= k:
                entries = [
                    (rgb, round(100 * count / visible_pixels, 2) if visible_pixels else 0.0)
                    for rgb, count in rgb_counts.items()
                ]
            else:
                clusters = clustering.extract_palette(rgb_counts, k)
                entries = [(c.rgb, c.weight) for c in clusters]

        # Weights are relative to the visible-pixel count, so palettes
        # from images with transparency still sum to 100%. A fully
        # transparent image yields an empty palette and no dominant color.
        if visible_pixels == 0:
            logger.warning(f"{file_path} has no visible (non-transparent) pixels")

        # Sort by weight descending, then apply the requested criterion
        entries.sort(key=lambda item: (-item[1], item[0]))

        # Dominant color is the highest-weight visible color, resolved on
        # the deterministic weight order so it does not depend on sort_by;
        # transparent pixels never count
        dominant_color: Optional[RGB] = entries[0][0] if entries else None

        oklch_values = {rgb: color_spaces.rgb_to_oklch(rgb) for rgb, _ in entries}

        if sort_by == "hue":
            entries.sort(
                key=lambda item: (
                    0.0 if item[0][0] == item[0][1] == item[0][2] else oklch_values[item[0]][2]
                )
            )
        elif sort_by == "saturation":
            entries.sort(key=lambda item: oklch_values[item[0]][1], reverse=True)
        elif sort_by == "brightness":
            entries.sort(key=lambda item: oklch_values[item[0]][0], reverse=True)

        # One ICC transform for the whole palette, not one per color
        cmyk_values = ColorConverter.rgb_to_cmyk_batch(
            [rgb for rgb, _ in entries], method=cmyk_method, profile=cmyk_profile
        )

        colors: List[ColorInfo] = []
        for idx, ((rgb, weight), cmyk) in enumerate(
            tqdm(zip(entries, cmyk_values), total=len(entries), desc="Analyzing colors")
        ):
            harmonies = (
                ColorHarmony.find_harmonies(rgb, engine=harmony_engine)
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

        if cmyk_method == "device_naive":
            cmyk_profile_name = DEVICE_NAIVE_CMYK_PROFILE_NAME
        elif cmyk_profile:
            cmyk_profile_name = str(Path(cmyk_profile))
        else:
            cmyk_profile_name = DEFAULT_CMYK_PROFILE_NAME

        return ImageInfo(
            filename=file_path.name,
            dimensions=dimensions,
            format=original_format,
            colors=colors,
            dominant_color=dominant_color,
            cmyk_profile=cmyk_profile_name,
            input_profile=input_profile_name,
            sort_by=sort_by,
        )

    def save_analysis(
        self,
        output_dir: Union[str, Path],
        image_info: ImageInfo,
        sort_by: Optional[str] = None,
        output_format: str = "txt",
        input_base: Optional[Path] = None,
        file_path: Optional[Path] = None,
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
        )

    def batch_process(
        self,
        input_dir: Union[str, Path],
        output_dir: Union[str, Path],
        sort_by: str = "frequency",
        max_colors: Union[int, str] = "auto",
        output_format: str = "txt",
        extractor: str = "perceptual",
        harmony_engine: str = "oklch",
        cmyk_profile: Optional[Union[str, Path]] = None,
        cmyk_method: str = "icc",
        input_profile: Optional[Union[str, Path]] = None,
    ) -> BatchResult:
        """Process all supported images in a directory recursively.

        Args:
            input_dir: Directory containing images to process.
            output_dir: Root directory where analysis results will be saved.
                Subdirectory structure from input_dir is mirrored.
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

        Returns:
            BatchResult summary with the number of supported files found,
            files written, and the paths that failed analysis or saving.
            Files that cannot be analyzed are skipped so the batch continues.

        Raises:
            ValueError: If output_format is 'dataframe', if output_format is
                not a supported format, or if any analysis option is invalid.
            FileNotFoundError: If input_dir does not exist.
            NotADirectoryError: If input_dir is not a directory.
        """
        if output_format == "dataframe":
            raise ValueError(
                "output_format='dataframe' is only supported by save_analysis; "
                "use 'json' for batch processing"
            )
        if output_format not in exporters.VALID_OUTPUT_FORMATS:
            raise ValueError(
                f"output_format must be one of {{'txt', 'json', 'css'}}, got {output_format!r}"
            )
        _validate_analysis_options(
            sort_by=sort_by,
            max_colors=max_colors,
            extractor=extractor,
            harmony_engine=harmony_engine,
            cmyk_method=cmyk_method,
        )
        input_dir = Path(input_dir)
        output_dir = Path(output_dir)
        if not input_dir.exists():
            raise FileNotFoundError(f"Input directory does not exist: {input_dir}")
        if not input_dir.is_dir():
            raise NotADirectoryError(f"Input path is not a directory: {input_dir}")

        total = 0
        succeeded = 0
        failed: List[Path] = []
        # sorted() gives a deterministic processing order across filesystems
        for file_path in tqdm(sorted(input_dir.rglob("*")), desc="Processing files"):
            if file_path.suffix.lower() not in self.SUPPORTED_FORMATS:
                continue
            total += 1
            logger.info(f"Processing {file_path}...")
            image_info = self.analyze_image(
                file_path,
                sort_by=sort_by,
                max_colors=max_colors,
                extractor=extractor,
                harmony_engine=harmony_engine,
                cmyk_profile=cmyk_profile,
                cmyk_method=cmyk_method,
                input_profile=input_profile,
            )
            if image_info is None:
                failed.append(file_path)
                continue
            try:
                self.save_analysis(
                    output_dir,
                    image_info,
                    sort_by=sort_by,
                    output_format=output_format,
                    input_base=input_dir,
                    file_path=file_path,
                )
            except OSError as exc:
                # Skip the failed file instead of aborting the batch
                logger.error(f"Error saving analysis for {file_path}: {exc}")
                failed.append(file_path)
                continue
            succeeded += 1

        if failed:
            logger.warning(
                f"{len(failed)} of {total} files failed: "
                f"{', '.join(str(path) for path in failed)}"
            )
        return BatchResult(total=total, succeeded=succeeded, failed=tuple(failed))
