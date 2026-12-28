"""Command-line interface for Color Analysis Tool.

This module provides the CLI entry point for the color analysis tool,
allowing users to analyze images from the command line.

Usage:
    color-analysis [-h] [-v] [-s {frequency,hue,saturation,brightness}]
                   [-c COLORS] [-f {txt,json,css}]
                   [--extractor {perceptual,legacy}]
                   [--harmony-engine {oklch,hsv_legacy}]
                   [--input-profile PATH] [--cmyk-profile PATH]
                   [--cmyk-method {icc,device_naive}]
                   [--alpha-policy {visible,composite}] [--background HEX]
                   [--max-pixels N] [--max-memory-mb MB]
                   [--time-budget-seconds SECONDS] [--allow-large-images]
                   [--fail-fast] [--verify-sources] [input] [output]

Examples:
    color-analysis image.jpg output/
    color-analysis images/ output/ -s hue -v
    color-analysis image.jpg output/ -c 32 -f json
    color-analysis image.jpg output/ -c 32 -f css
    color-analysis image.jpg output/ --extractor legacy --harmony-engine hsv_legacy
    color-analysis logo.png output/ --alpha-policy composite --background "#ffffff"
    color-analysis image.jpg output/ --max-pixels 4000000
    color-analysis image.jpg output/ --allow-large-images
    color-analysis --verify-sources
"""

import argparse
import logging
import math
import sys
from pathlib import Path

from .analyzer import ImageAnalyzer, _validate_alpha_options
from .verification import format_verification_report, verify_sources

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


def _build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="color-analysis",
        description="Deterministic, color-managed color analysis for computational color research",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  color-analysis image.jpg output/                      Analyze single image
  color-analysis images/ output/                        Batch process directory
  color-analysis image.jpg output/ -s hue               Sort by hue
  color-analysis image.jpg output/ -c 32                Reduce to 32 colors
  color-analysis image.jpg output/ -f json              Output as JSON
  color-analysis images/ output/ -c 64 -f json -v       Full options
  color-analysis images/ output/ --fail-fast            Stop after first failure
  color-analysis image.jpg output/ --extractor legacy   v1 extraction pipeline
  color-analysis logo.png output/ --alpha-policy composite --background "#ffffff"
  color-analysis image.jpg output/ --allow-large-images  Allow warning-band images
  color-analysis --verify-sources                       Rerun reference checks

For more information, visit: https://github.com/MichailSemoglou/color-analysis-tool
        """,
    )
    parser.add_argument(
        "input",
        nargs="?",
        help="Path to input file or directory (required unless --verify-sources is used)",
        type=Path,
    )
    parser.add_argument(
        "output",
        nargs="?",
        help="Path to output directory (required unless --verify-sources is used)",
        type=Path,
    )
    parser.add_argument(
        "-s",
        "--sort",
        choices=["frequency", "hue", "saturation", "brightness"],
        default="frequency",
        help="Sort colors by specified criterion (default: frequency)",
    )
    parser.add_argument(
        "-c",
        "--colors",
        default="auto",
        metavar="N",
        help=(
            "Reduce the image to at most N colors (1-256) before analysis. "
            "0 disables palette reduction; analysis enriches at most 4096 colors. "
            "'auto' (default) bounds the palette automatically"
        ),
    )
    parser.add_argument(
        "-f",
        "--format",
        choices=["txt", "json", "css"],
        default="txt",
        dest="output_format",
        help=(
            "Output format (default: txt). "
            "'css' emits three design-token files: "
            "{name}_tokens.css (CSS custom properties, HEX and OkLCh), "
            "{name}_tokens.json (W3C Design Token format), and "
            "{name}_tailwind.css (Tailwind CSS v4 @theme)."
        ),
    )
    parser.add_argument(
        "--extractor",
        choices=["perceptual", "legacy"],
        default="perceptual",
        help=(
            "Palette extraction engine (default: perceptual). "
            "'perceptual' clusters colors with deterministic k-means++ in "
            "OKLab and merges near-duplicates (CIEDE2000 2.2); "
            "'legacy' reproduces the v1 exact-counting pipeline"
        ),
    )
    parser.add_argument(
        "--harmony-engine",
        choices=["oklch", "hsv_legacy"],
        default="oklch",
        dest="harmony_engine",
        help=(
            "Harmony candidate engine (default: oklch). 'oklch' applies fixed "
            "hue offsets in OkLCh with CSS Color 4 gamut mapping; "
            "'hsv_legacy' reproduces the v1 HSV hue rotation"
        ),
    )
    parser.add_argument(
        "--input-profile",
        metavar="PATH",
        default=None,
        dest="input_profile",
        help=(
            "Path to a source ICC profile; overrides an embedded profile "
            "(untagged CMYK defaults to FOGRA39, other images to sRGB)"
        ),
    )
    parser.add_argument(
        "--cmyk-profile",
        metavar="PATH",
        default=None,
        dest="cmyk_profile",
        help=(
            "Path to a custom CMYK ICC profile for the CMYK values "
            "(default: bundled FOGRA39 profile, ISO Coated v2)"
        ),
    )
    parser.add_argument(
        "--cmyk-method",
        choices=["icc", "device_naive"],
        default="icc",
        dest="cmyk_method",
        help=("CMYK conversion method (default: icc). 'device_naive' reproduces the v1 formula"),
    )
    parser.add_argument(
        "--alpha-policy",
        choices=["visible", "composite"],
        default="visible",
        dest="alpha_policy",
        help=(
            "Alpha handling policy (default: visible). 'visible' counts pixels "
            "with any nonzero alpha using their original RGB channels; "
            "'composite' composites them over --background before palette "
            "weighting and contrast. Fully transparent pixels are excluded in "
            "both policies"
        ),
    )
    parser.add_argument(
        "--background",
        metavar="HEX",
        default=None,
        help=(
            "Background color for --alpha-policy composite, as a 3- or 6-digit "
            "hex string with an optional leading '#'"
        ),
    )
    parser.add_argument(
        "--max-pixels",
        metavar="N",
        default=None,
        dest="max_pixels",
        help=(
            "Fail images whose width times height exceeds N pixels before "
            "decoding. Applied alongside Pillow's pixel limit; the smallest "
            "limit wins"
        ),
    )
    parser.add_argument(
        "--max-memory-mb",
        metavar="MB",
        default=None,
        dest="max_memory_mb",
        help=(
            "Fail images whose decoded RGBA size would exceed MB MiB (four "
            "bytes per pixel); with --max-pixels, the smaller limit applies. "
            "Composite alpha mode temporarily allocates additional full-size "
            "RGBA and alpha buffers, so allow roughly three times the decoded "
            "image size"
        ),
    )
    parser.add_argument(
        "--time-budget-seconds",
        metavar="SECONDS",
        default=None,
        dest="time_budget_seconds",
        help=(
            "Cooperative wall-clock budget in seconds (positive finite number). "
            "Checked at phase boundaries: after open and convert, after "
            "visible-color counting, before and after clustering, and before, "
            "during, and after color enrichment. Decoding and a single counting "
            "or clustering pass cannot be interrupted mid-step"
        ),
    )
    parser.add_argument(
        "--allow-large-images",
        action="store_true",
        help=(
            "Allow images in Pillow's decompression-bomb warning band (above its "
            "default pixel limit up to twice that limit); by default those images "
            "are rejected. Explicit --max-pixels and --max-memory-mb budgets still "
            "apply"
        ),
    )
    parser.add_argument(
        "--fail-fast",
        action="store_true",
        help="Stop a batch after its first failure and mark remaining supported images as skipped",
    )
    parser.add_argument(
        "--verify-sources",
        action="store_true",
        help=(
            "Rerun the published CIEDE2000, OKLab, WCAG 2.2, and APCA "
            "reference checks and report the source versions used, then exit"
        ),
    )
    parser.add_argument("-v", "--verbose", help="Enable verbose logging", action="store_true")
    parser.add_argument("--version", action="version", version=f"%(prog)s {_get_version()}")

    return parser


def _parse_colors(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int | str:
    """Validate paths and parse the palette-size option."""
    missing = [
        name for name, value in (("input", args.input), ("output", args.output)) if value is None
    ]
    if missing:
        parser.error(f"the following arguments are required: {', '.join(missing)}")
    if args.colors == "auto":
        return "auto"
    try:
        colors = int(args.colors)
    except ValueError:
        parser.error("--colors must be 'auto' or an integer between 0 and 256")
    if not 0 <= colors <= 256:
        parser.error("--colors must be 'auto' or an integer between 0 and 256")
    return colors


def _parse_alpha_options(args: argparse.Namespace, parser: argparse.ArgumentParser) -> str | None:
    """Validate alpha policy options and return the normalized background."""
    try:
        return _validate_alpha_options(args.alpha_policy, args.background)
    except ValueError as exc:
        parser.error(str(exc))


def _parse_positive_int_option(
    value: str | None, option: str, parser: argparse.ArgumentParser
) -> int | None:
    """Parse an optional positive-integer CLI value."""
    if value is None:
        return None
    try:
        parsed = int(value)
    except ValueError:
        parser.error(f"{option} must be a positive integer")
    if parsed < 1:
        parser.error(f"{option} must be a positive integer")
    return parsed


def _parse_positive_float_option(
    value: str | None, option: str, parser: argparse.ArgumentParser
) -> float | None:
    """Parse an optional positive finite floating-point CLI value."""
    if value is None:
        return None
    try:
        parsed = float(value)
    except ValueError:
        parser.error(f"{option} must be a positive finite number")
    if not math.isfinite(parsed) or parsed <= 0:
        parser.error(f"{option} must be a positive finite number")
    return parsed


def _parse_budget_options(
    args: argparse.Namespace, parser: argparse.ArgumentParser
) -> tuple[int | None, int | None, float | None]:
    """Parse the optional pixel, memory, and time budget CLI options."""
    return (
        _parse_positive_int_option(args.max_pixels, "--max-pixels", parser),
        _parse_positive_int_option(args.max_memory_mb, "--max-memory-mb", parser),
        _parse_positive_float_option(args.time_budget_seconds, "--time-budget-seconds", parser),
    )


def _run_single(
    args: argparse.Namespace,
    analyzer: ImageAnalyzer,
    colors: int | str,
    alpha_policy: str,
    background: str | None,
    max_pixels: int | None = None,
    max_memory_mb: int | None = None,
    time_budget_seconds: float | None = None,
    allow_large_images: bool = False,
) -> None:
    """Analyze and save one image."""
    logger.info(f"Analyzing single file: {args.input}")
    image_info = analyzer.analyze_image(
        args.input,
        sort_by=args.sort,
        max_colors=colors,
        extractor=args.extractor,
        harmony_engine=args.harmony_engine,
        cmyk_profile=args.cmyk_profile,
        cmyk_method=args.cmyk_method,
        input_profile=args.input_profile,
        alpha_policy=alpha_policy,
        background=background,
        max_pixels=max_pixels,
        max_memory_mb=max_memory_mb,
        time_budget_seconds=time_budget_seconds,
        allow_large_images=allow_large_images,
    )
    if image_info is None:
        logger.error("Failed to analyze image")
        sys.exit(1)
    analyzer.save_analysis(
        args.output,
        image_info,
        sort_by=args.sort,
        output_format=args.output_format,
    )
    logger.info("Analysis complete!")


def _run_batch(
    args: argparse.Namespace,
    analyzer: ImageAnalyzer,
    colors: int | str,
    alpha_policy: str,
    background: str | None,
    max_pixels: int | None = None,
    max_memory_mb: int | None = None,
    time_budget_seconds: float | None = None,
    allow_large_images: bool = False,
) -> None:
    """Analyze a directory and enforce batch exit semantics."""
    logger.info(f"Batch processing directory: {args.input}")
    result = analyzer.batch_process(
        args.input,
        args.output,
        sort_by=args.sort,
        max_colors=colors,
        output_format=args.output_format,
        extractor=args.extractor,
        harmony_engine=args.harmony_engine,
        cmyk_profile=args.cmyk_profile,
        cmyk_method=args.cmyk_method,
        input_profile=args.input_profile,
        fail_fast=args.fail_fast,
        alpha_policy=alpha_policy,
        background=background,
        max_pixels=max_pixels,
        max_memory_mb=max_memory_mb,
        time_budget_seconds=time_budget_seconds,
        allow_large_images=allow_large_images,
    )
    if result.failed:
        logger.error(
            f"Batch processing failed for {len(result.failed)} of {result.total} images; "
            f"{result.skipped} skipped"
        )
        sys.exit(1)
    if result.total == 0:
        logger.error("No supported images found for batch processing")
        sys.exit(1)
    logger.info(
        f"Batch processing complete! ({result.succeeded} of {result.total} images; "
        f"{result.skipped} skipped)"
    )


def main() -> None:
    """Main entry point for the CLI."""
    parser = _build_parser()
    args = parser.parse_args()
    if args.verify_sources:
        results = verify_sources()
        print(format_verification_report(results))
        if not all(result.ok for result in results):
            sys.exit(1)
        return

    colors = _parse_colors(args, parser)
    background = _parse_alpha_options(args, parser)
    max_pixels, max_memory_mb, time_budget_seconds = _parse_budget_options(args, parser)
    if args.verbose:
        logger.setLevel(logging.DEBUG)
        logging.getLogger("color_analysis_tool").setLevel(logging.DEBUG)
    analyzer = ImageAnalyzer()
    try:
        if args.input.is_file():
            _run_single(
                args,
                analyzer,
                colors,
                args.alpha_policy,
                background,
                max_pixels=max_pixels,
                max_memory_mb=max_memory_mb,
                time_budget_seconds=time_budget_seconds,
                allow_large_images=args.allow_large_images,
            )
        elif args.input.is_dir():
            _run_batch(
                args,
                analyzer,
                colors,
                args.alpha_policy,
                background,
                max_pixels=max_pixels,
                max_memory_mb=max_memory_mb,
                time_budget_seconds=time_budget_seconds,
                allow_large_images=args.allow_large_images,
            )
        else:
            logger.error(f"Invalid input path: {args.input}")
            sys.exit(1)
    except KeyboardInterrupt:
        logger.info("\nProcess interrupted by user")
        sys.exit(130)
    except Exception as e:
        if args.verbose:
            logger.exception(f"An unexpected error occurred: {e}")
        else:
            logger.error(f"An error occurred: {e}")
        sys.exit(1)


def _get_version() -> str:
    """Get the package version."""
    try:
        from . import __version__

        return __version__
    except ImportError:
        return "unknown"


if __name__ == "__main__":
    main()
