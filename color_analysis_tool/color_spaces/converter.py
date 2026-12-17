"""Color conversion utilities and ICC-based CMYK conversion."""

from __future__ import annotations

import io
from functools import lru_cache
from importlib import resources as importlib_resources
from pathlib import Path
from typing import Iterable, List, Optional, Tuple, Union, cast

from PIL import Image

try:
    from PIL import ImageCms

    _HAS_IMAGECMS = True
except ImportError:  # pragma: no cover - Pillow wheels always bundle lcms
    ImageCms = None  # type: ignore[assignment]
    _HAS_IMAGECMS = False

from ..provenance import ProfileRecord, clean_profile_name, sha256_hex
from . import core as color_spaces
from .core import RGB, _validate_rgb

CMYK = Tuple[int, int, int, int]

# Bundled ICC profile for the default sRGB -> CMYK conversion (FOGRA39,
# ISO Coated v2 by the European Color Initiative); loaded lazily from
# package data, replaceable via the profile argument of rgb_to_cmyk
DEFAULT_CMYK_PROFILE = "ISOcoated_v2_eci.icc"

# Display name recorded in outputs for the default CMYK conversion
DEFAULT_CMYK_PROFILE_NAME = "FOGRA39 (ISO Coated v2)"

# Recorded in outputs when device_naive performs the conversion without a profile
DEVICE_NAIVE_CMYK_PROFILE_NAME = "device_naive formula, no ICC profile"


@lru_cache(maxsize=1)
def _bundled_cmyk_profile_bytes() -> bytes:
    """Load the bundled FOGRA39 profile once."""
    return (
        importlib_resources.files("color_analysis_tool")
        .joinpath("profiles")
        .joinpath(DEFAULT_CMYK_PROFILE)
        .read_bytes()
    )


@lru_cache(maxsize=1)
def _bundled_cmyk_profile_sha256() -> str:
    """Return the SHA-256 digest of the bundled FOGRA39 profile."""
    return sha256_hex(_bundled_cmyk_profile_bytes())


def _read_profile_bytes(profile: Union[str, Path]) -> bytes:
    """Read an explicit ICC profile, wrapping filesystem errors.

    Args:
        profile: Path to a custom ICC profile.

    Returns:
        Raw profile bytes.

    Raises:
        OSError: If the profile cannot be read.
    """
    try:
        return Path(profile).read_bytes()
    except OSError as exc:
        raise OSError(f"cannot open profile: {profile}") from exc


def _resolve_icc_profile(
    profile: Optional[Union[str, Path]],
) -> Tuple[ProfileRecord, bytes]:
    """Return the provenance record and bytes of an ICC CMYK profile.

    Args:
        profile: Optional custom profile path, or None for the bundled
            FOGRA39 profile.

    Returns:
        Provenance record and raw profile bytes.

    Raises:
        OSError: If an explicit profile cannot be read.
    """
    if profile is None:
        return (
            ProfileRecord(DEFAULT_CMYK_PROFILE_NAME, "assumed", _bundled_cmyk_profile_sha256()),
            _bundled_cmyk_profile_bytes(),
        )
    profile_path = Path(profile)
    profile_bytes = _read_profile_bytes(profile_path)
    return (
        ProfileRecord(clean_profile_name(profile_path.name), "explicit", sha256_hex(profile_bytes)),
        profile_bytes,
    )


def cmyk_profile_record(
    method: str = "icc",
    profile: Optional[Union[str, Path]] = None,
) -> ProfileRecord:
    """Return the provenance record for a CMYK conversion configuration.

    Args:
        method: CMYK conversion method, 'icc' or 'device_naive'.
        profile: Optional explicit ICC profile path used with method='icc'.

    Returns:
        ProfileRecord describing the profile or formula behind the CMYK
        values. Explicit profile files carry their basename as the display
        name and the SHA-256 digest of their contents; the bundled FOGRA39
        profile carries its built-in name and digest; the device-naive
        formula carries sha256 None.

    Raises:
        ValueError: If method is not 'icc' or 'device_naive'.
        OSError: If an explicit profile cannot be read.
    """
    if method not in {"icc", "device_naive"}:
        raise ValueError(f"method must be 'icc' or 'device_naive', got {method!r}")
    if method == "device_naive":
        return ProfileRecord(DEVICE_NAIVE_CMYK_PROFILE_NAME, "assumed", None)
    record, _ = _resolve_icc_profile(profile)
    return record


class ColorConverter:
    """Utility class for color space conversions.

    Example:
        >>> ColorConverter.rgb_to_hex((255, 128, 0))
        '#ff8000'
        >>> ColorConverter.hex_to_rgb("#f80")
        (255, 136, 0)
        >>> ColorConverter.rgb_to_cmyk(255, 0, 0, method="device_naive")
        (0, 100, 100, 0)
    """

    @staticmethod
    def hex_to_rgb(hex_color: str) -> RGB:
        """Convert hexadecimal color to RGB.

        Accepts six-digit hex strings ('#FF5733' or 'FF5733') and the
        three-digit CSS shorthand ('#f53' or 'f53'), which is expanded
        per CSS rules ('f53' is treated as 'ff5533').

        Args:
            hex_color: Hexadecimal color string, with optional leading '#'

        Returns:
            RGB tuple of (red, green, blue) values (0-255)

        Raises:
            ValueError: If hex_color is not a string or is not a valid 3- or
                6-digit hexadecimal color.
        """
        if not isinstance(hex_color, str):
            raise ValueError(f"Invalid hex color {hex_color!r}: expected a string")
        value = hex_color.removeprefix("#")
        if len(value) == 3:
            # Expand CSS shorthand, e.g. 'f53' -> 'ff5533'
            value = "".join(c * 2 for c in value)
        if len(value) != 6 or any(c not in "0123456789abcdefABCDEF" for c in value):
            raise ValueError(f"Invalid hex color {hex_color!r}: expected 3 or 6 hexadecimal digits")
        r, g, b = (int(value[i:i + 2], 16) for i in (0, 2, 4))  # fmt: skip
        return (r, g, b)

    @staticmethod
    def rgb_to_hex(rgb: RGB) -> str:
        """Convert RGB color to hexadecimal.

        Args:
            rgb: RGB tuple of (red, green, blue) values (0-255)

        Returns:
            Hexadecimal color string (e.g., '#ff5733')

        Raises:
            ValueError: If rgb does not hold three channel values in 0-255.
        """
        _validate_rgb(rgb, "rgb_to_hex")
        return "#{:02x}{:02x}{:02x}".format(*rgb)

    @staticmethod
    def rgb_to_cmyk(
        r: int,
        g: int,
        b: int,
        method: str = "icc",
        profile: Optional[Union[str, Path]] = None,
    ) -> CMYK:
        """Convert RGB color to CMYK.

        Args:
            r: Red value (0-255)
            g: Green value (0-255)
            b: Blue value (0-255)
            method: 'icc' (default) converts through ICC profiles using
                Pillow's LittleCMS binding, from sRGB to the bundled
                FOGRA39 profile (ISO Coated v2) with perceptual intent,
                producing print-meaningful values. 'device_naive' applies
                the classic undercolor-removal formula, which performs no
                gamut mapping and corresponds to no real press condition.
            profile: Optional path to a custom CMYK ICC profile used
                instead of the bundled default when method='icc'

        Returns:
            CMYK tuple of (cyan, magenta, yellow, black) percentages (0-100)

        Raises:
            ValueError: If a channel value falls outside 0-255, method is
                not 'icc' or 'device_naive', or a custom profile cannot
                build an sRGB to CMYK transform.
            RuntimeError: If method='icc' but Pillow lacks LittleCMS support.
            OSError: If a custom profile path cannot be opened or parsed.
        """
        _validate_rgb((r, g, b), "rgb_to_cmyk")
        return ColorConverter.rgb_to_cmyk_batch([(r, g, b)], method=method, profile=profile)[0]

    @staticmethod
    def rgb_to_cmyk_batch(
        colors: Iterable[RGB],
        method: str = "icc",
        profile: Optional[Union[str, Path]] = None,
    ) -> List[CMYK]:
        """Convert multiple RGB colors to CMYK in a single pass.

        Batching applies the ICC profile transform once for the whole list
        instead of once per color, which matters for large palettes (for
        example max_colors=0 on a high-color image).

        Args:
            colors: Iterable of RGB tuples (0-255 channels)
            method: 'icc' (default) or 'device_naive', as in rgb_to_cmyk
            profile: Optional path to a custom CMYK ICC profile used
                instead of the bundled default when method='icc'

        Returns:
            List of CMYK tuples (percentages 0-100), aligned with the
            input order

        Raises:
            ValueError: If any color has a channel value outside 0-255,
                method is not 'icc' or 'device_naive', or a custom profile
                cannot build an sRGB to CMYK transform.
            RuntimeError: If method='icc' but Pillow lacks LittleCMS support.
            OSError: If a custom profile path cannot be opened or parsed.
        """
        _, values = _cmyk_batch_with_record(colors, method=method, profile=profile)
        return values

    @staticmethod
    def _rgb_to_cmyk_icc(
        rgbs: List[RGB],
        profile: Optional[Union[str, Path]],
        profile_bytes: bytes,
    ) -> List[CMYK]:
        """Convert RGB tuples through the sRGB to CMYK ICC transform.

        Args:
            rgbs: Validated RGB tuples.
            profile: Optional custom profile path, or None for the bundled
                FOGRA39 profile.
            profile_bytes: Profile content used to build or find the cached
                transform.

        Returns:
            CMYK tuples aligned with rgbs. Empty input still validates the
            profile transform.

        Raises:
            OSError: If the profile cannot be opened or parsed.
            ValueError: If the profile cannot build an sRGB to CMYK transform.
        """
        label: Union[str, Path] = profile if profile is not None else DEFAULT_CMYK_PROFILE
        transform = ColorConverter._cmyk_transform(profile_bytes, label)
        if not rgbs:
            return []
        strip = Image.new("RGB", (len(rgbs), 1))
        strip.putdata(rgbs)
        converted = transform.apply(strip)
        result: List[CMYK] = []
        for c, m, y, k in cast(Iterable[Tuple[int, int, int, int]], converted.get_flattened_data()):
            result.append(
                (
                    round(c / 255 * 100),
                    round(m / 255 * 100),
                    round(y / 255 * 100),
                    round(k / 255 * 100),
                )
            )
        return result

    @staticmethod
    def _cmyk_transform(
        profile_bytes: bytes,
        label: Union[str, Path],
    ) -> ImageCms.ImageCmsTransform:
        """Return the sRGB -> CMYK transform for profile content.

        Transforms are cached by profile bytes rather than path, so a file
        replaced at the same path cannot reuse a transform built from old
        content.

        Args:
            profile_bytes: Raw ICC profile content.
            label: Profile name or path used in error messages.

        Returns:
            Cached or newly built sRGB to CMYK transform.

        Raises:
            OSError: If the profile cannot be opened or parsed.
            ValueError: If the profile cannot build an sRGB to CMYK
                transform.
        """
        try:
            return ColorConverter._cached_cmyk_transform(profile_bytes)
        except (OSError, ImageCms.PyCMSError) as exc:
            try:
                ImageCms.ImageCmsProfile(io.BytesIO(profile_bytes))
            except (OSError, ImageCms.PyCMSError) as open_exc:
                raise OSError(f"cannot open profile: {label}") from open_exc
            raise ValueError(f"cannot build sRGB to CMYK transform with profile: {label}") from exc

    @staticmethod
    @lru_cache(maxsize=4)
    def _cached_cmyk_transform(profile_bytes: bytes) -> ImageCms.ImageCmsTransform:
        """Build an sRGB -> CMYK transform, cached by profile content."""
        cmyk_profile = ImageCms.ImageCmsProfile(io.BytesIO(profile_bytes))
        srgb_profile = ImageCms.createProfile("sRGB")
        return ImageCms.buildTransformFromOpenProfiles(srgb_profile, cmyk_profile, "RGB", "CMYK")

    @staticmethod
    def _rgb_to_cmyk_naive(r: int, g: int, b: int) -> CMYK:
        """Device-naive RGB to CMYK formula (no color management)."""
        if r == g == b == 0:
            return (0, 0, 0, 100)

        c = 1 - r / 255
        m = 1 - g / 255
        y = 1 - b / 255
        k = min(c, m, y)

        c = (c - k) / (1 - k)
        m = (m - k) / (1 - k)
        y = (y - k) / (1 - k)

        return (
            round(c * 100),
            round(m * 100),
            round(y * 100),
            round(k * 100),
        )

    @staticmethod
    def rgb_to_oklab(rgb: RGB) -> color_spaces.OKLab:
        """Convert RGB to OKLab (Ottosson 2020).

        Args:
            rgb: RGB tuple of (red, green, blue) values (0-255)

        Returns:
            OKLab tuple (L in 0-1, a and b unbounded)

        Raises:
            ValueError: If rgb does not hold three channel values in 0-255.
        """
        _validate_rgb(rgb, "rgb_to_oklab")
        return color_spaces.rgb_to_oklab(rgb)

    @staticmethod
    def rgb_to_oklch(rgb: RGB) -> color_spaces.OKLCh:
        """Convert RGB to OkLCh (cylindrical OKLab).

        Args:
            rgb: RGB tuple of (red, green, blue) values (0-255)

        Returns:
            OkLCh tuple (L in 0-1, C >= 0, H in degrees 0-360)

        Raises:
            ValueError: If rgb does not hold three channel values in 0-255.
        """
        _validate_rgb(rgb, "rgb_to_oklch")
        return color_spaces.rgb_to_oklch(rgb)

    @staticmethod
    def rgb_to_xyz(rgb: RGB) -> color_spaces.XYZ:
        """Convert RGB to CIE XYZ (D65, Y normalized to 1).

        Args:
            rgb: RGB tuple of (red, green, blue) values (0-255)

        Returns:
            XYZ tuple with Y in 0-1

        Raises:
            ValueError: If rgb does not hold three channel values in 0-255.
        """
        _validate_rgb(rgb, "rgb_to_xyz")
        return color_spaces.rgb_to_xyz(rgb)

    @staticmethod
    def rgb_to_lab(rgb: RGB) -> color_spaces.LAB:
        """Convert RGB to CIELAB (D65, CIE 1976).

        Args:
            rgb: RGB tuple of (red, green, blue) values (0-255)

        Returns:
            LAB tuple (L in 0-100)

        Raises:
            ValueError: If rgb does not hold three channel values in 0-255.
        """
        _validate_rgb(rgb, "rgb_to_lab")
        return color_spaces.rgb_to_lab(rgb)


def _cmyk_batch_with_record(
    colors: Iterable[RGB],
    method: str = "icc",
    profile: Optional[Union[str, Path]] = None,
) -> Tuple[ProfileRecord, List[CMYK]]:
    """Convert colors to CMYK and record the profile from one read.

    Reading an explicit profile once keeps the recorded SHA-256 digest and
    the transform built from the same bytes even if the file changes
    between calls.

    Args:
        colors: Iterable of RGB tuples (0-255 channels).
        method: 'icc' (default) or 'device_naive'.
        profile: Optional path to a custom CMYK ICC profile used when
            method='icc'.

    Returns:
        Provenance record and CMYK tuples aligned with the input order.

    Raises:
        ValueError: If a color has a channel outside 0-255, method is
            invalid, or a custom profile cannot build an sRGB to CMYK
            transform.
        RuntimeError: If method='icc' but Pillow lacks LittleCMS support.
        OSError: If a custom profile path cannot be opened or parsed.
    """
    rgbs = list(colors)
    for rgb in rgbs:
        _validate_rgb(rgb, "rgb_to_cmyk_batch")
    if method not in {"icc", "device_naive"}:
        raise ValueError(f"method must be 'icc' or 'device_naive', got {method!r}")
    if method == "device_naive":
        record = ProfileRecord(DEVICE_NAIVE_CMYK_PROFILE_NAME, "assumed", None)
        return record, [ColorConverter._rgb_to_cmyk_naive(r, g, b) for r, g, b in rgbs]
    if not _HAS_IMAGECMS:
        raise RuntimeError("ICC conversion requires Pillow with LittleCMS (ImageCms) support")
    record, profile_bytes = _resolve_icc_profile(profile)
    return record, ColorConverter._rgb_to_cmyk_icc(rgbs, profile, profile_bytes)
