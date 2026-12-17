"""ICC-managed ingestion into the sRGB working space.

Reference:
    International Color Consortium, ICC.1:2022,
    https://www.color.org/specification/ICC.1-2022-05.pdf
"""

import io
from importlib import resources as importlib_resources
from pathlib import Path
from typing import Optional, Tuple, Union, cast

from PIL import Image

try:
    from PIL import ImageCms

    _HAS_IMAGECMS = True
except ImportError:  # pragma: no cover - Pillow wheels always bundle lcms
    ImageCms = None  # type: ignore[assignment]
    _HAS_IMAGECMS = False

from ..provenance import ProfileRecord, clean_profile_name, sha256_hex
from .converter import DEFAULT_CMYK_PROFILE, DEFAULT_CMYK_PROFILE_NAME


class InputProfileError(OSError):
    """An explicit input ICC profile cannot be loaded."""


def convert_image_to_srgb(
    image: Image.Image,
    input_profile: Optional[Union[str, Path]] = None,
) -> Tuple[Image.Image, ProfileRecord]:
    """Convert an image to RGBA in the sRGB working space.

    An explicit profile overrides an embedded profile. Embedded profiles are
    used when present. Untagged CMYK images use the bundled FOGRA39 profile;
    other untagged images are assumed to be sRGB. Alpha is preserved outside
    the ICC transform.

    Args:
        image: Open Pillow image, optionally carrying icc_profile metadata
        input_profile: Optional path to an explicit source ICC profile

    Returns:
        RGBA image in sRGB and a ProfileRecord describing the source profile

    Raises:
        InputProfileError: If input_profile cannot be loaded
        RuntimeError: If managed ingestion requires unavailable LittleCMS support
        OSError: If an embedded profile cannot be read
        ValueError: If a profile is incompatible with the image mode
    """
    embedded_profile = image.info.get("icc_profile")
    if input_profile is None and not embedded_profile and image.mode != "CMYK":
        return image.convert("RGBA"), ProfileRecord("sRGB", "assumed", None)
    if not _HAS_IMAGECMS:
        raise RuntimeError("ICC input conversion requires Pillow with LittleCMS (ImageCms) support")

    if input_profile is not None:
        profile_path = Path(input_profile)
        try:
            profile_bytes = profile_path.read_bytes()
            source_profile = ImageCms.ImageCmsProfile(io.BytesIO(profile_bytes))
        except (OSError, ValueError, ImageCms.PyCMSError) as exc:
            raise InputProfileError(f"cannot open profile: {input_profile}") from exc
        profile_record = ProfileRecord(
            clean_profile_name(profile_path.name), "explicit", sha256_hex(profile_bytes)
        )
    elif embedded_profile:
        try:
            embedded_bytes = bytes(embedded_profile)
            source_profile = ImageCms.ImageCmsProfile(io.BytesIO(embedded_bytes))
            profile_record = ProfileRecord(
                clean_profile_name(ImageCms.getProfileName(source_profile)),
                "embedded",
                sha256_hex(embedded_bytes),
            )
        except ImageCms.PyCMSError as exc:
            raise ValueError(f"Cannot read embedded ICC profile: {exc}") from exc
    else:
        profile_data = (
            importlib_resources.files("color_analysis_tool")
            .joinpath("profiles")
            .joinpath(DEFAULT_CMYK_PROFILE)
            .read_bytes()
        )
        source_profile = ImageCms.ImageCmsProfile(io.BytesIO(profile_data))
        profile_record = ProfileRecord(
            DEFAULT_CMYK_PROFILE_NAME, "assumed", sha256_hex(profile_data)
        )

    source_mode = {"RGBA": "RGB", "LA": "L"}.get(image.mode, image.mode)
    if source_mode not in {"RGB", "CMYK", "L", "LAB"}:
        source_mode = "RGB"
    source = image if image.mode == source_mode else image.convert(source_mode)
    try:
        converted = cast(
            Image.Image,
            ImageCms.profileToProfile(
                source,
                source_profile,
                ImageCms.createProfile("sRGB"),
                outputMode="RGB",
            ),
        )
    except ImageCms.PyCMSError as exc:
        raise ValueError(f"Cannot transform image to sRGB: {exc}") from exc
    converted.putalpha(image.convert("RGBA").getchannel("A"))
    return converted, profile_record
