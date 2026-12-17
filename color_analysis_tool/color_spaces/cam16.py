"""CAM16 color appearance model and CAM16-UCS uniform color space.

Pure-Python implementation of the CAM16 forward model and CAM16-UCS
uniform color space of Li et al. (2017), with explicit viewing-condition
parameters. All correlates except hue quadrature, and all CAM16-UCS
coordinates, match the formulation used by colour-science and Renoir.
Hue quadrature follows Appendix A of Li et al. (2017) across the
wrap-around hue intervals, where colour-science uses different
special-case formulas; hue quadrature does not enter CAM16-UCS. The model
is distinct from CIE 248:2022 CIECAM16, which changes chromatic
adaptation and post-adaptation compression.

References:
    Li, C., Li, Z., Wang, Z., Xu, Y., Luo, M. R., Cui, G., Melgosa, M.,
        Brill, M. H., & Pointer, M. (2017). Comprehensive color
        solutions: CAM16, CAT16, and CAM16-UCS. Color Research &
        Application, 42(6), 703-718. https://doi.org/10.1002/col.22131
"""

import math
from dataclasses import dataclass
from typing import Tuple

from .core import (
    RGB,
    XYZ,
    OKLab,
    _linear_srgb_to_xyz,
    _oklab_to_linear_srgb,
    rgb_to_xyz,
)

CAM16UCS = Tuple[float, float, float]

# CAT16 chromatic adaptation matrix (Li et al. 2017)
_M16 = (
    (0.401288, 0.650173, -0.051461),
    (-0.250268, 1.204414, 0.045854),
    (-0.002079, 0.048952, 0.953127),
)

# CAM16-UCS lightness and colorfulness coefficients (Li et al. 2017)
_UCS_C1 = 0.007
_UCS_C2 = 0.0228


def _apply_cat16(x: float, y: float, z: float) -> Tuple[float, float, float]:
    """Apply the CAT16 matrix to CIE XYZ."""
    return (
        _M16[0][0] * x + _M16[0][1] * y + _M16[0][2] * z,
        _M16[1][0] * x + _M16[1][1] * y + _M16[1][2] * z,
        _M16[2][0] * x + _M16[2][1] * y + _M16[2][2] * z,
    )


@dataclass(frozen=True)
class Surround:
    """Surround induction factors for CAM16 viewing conditions.

    Attributes:
        f: Surround factor in the degree-of-adaptation formula.
        c: Impact of surround on contrast.
        n_c: Chromatic induction factor.
    """

    f: float
    c: float
    n_c: float

    def __post_init__(self) -> None:
        """Reject non-finite or non-positive surround factors."""
        factors = (self.f, self.c, self.n_c)
        if not all(math.isfinite(value) and value > 0.0 for value in factors):
            raise ValueError("Surround factors must be finite and positive")


SURROUND_AVERAGE = Surround(f=1.0, c=0.69, n_c=1.0)
SURROUND_DIM = Surround(f=0.9, c=0.59, n_c=0.9)
SURROUND_DARK = Surround(f=0.8, c=0.525, n_c=0.8)


@dataclass(frozen=True)
class ViewingConditions:
    """Explicit viewing conditions for the CAM16 forward model.

    Attributes:
        xyz_white: Reference white in CIE XYZ with Y in 0-100.
        l_adapting: Adapting field luminance L_A in cd/m^2.
        y_background: Luminous factor of the background Y_b on the same
            0-100 scale as Y in xyz_white.
        surround: Surround induction factors.
        discount_illuminant: Whether to discount the illuminant fully,
            setting the degree of adaptation D to 1.
    """

    xyz_white: XYZ
    l_adapting: float
    y_background: float = 20.0
    surround: Surround = SURROUND_AVERAGE
    discount_illuminant: bool = False

    def __post_init__(self) -> None:
        """Reject invalid viewing-condition values and adapted white points.

        Raises:
            ValueError: If xyz_white does not hold three components, if a
                viewing-condition value is not finite and positive, or if
                the CAT16-adapted white point is not finite and positive.
        """
        if len(self.xyz_white) != 3:
            raise ValueError("xyz_white must contain three XYZ components")
        values = (*self.xyz_white, self.l_adapting, self.y_background)
        if not all(math.isfinite(value) and value > 0.0 for value in values):
            raise ValueError("Viewing conditions must be finite and positive")
        adapted = _apply_cat16(*self.xyz_white)
        if not all(math.isfinite(value) and value > 0.0 for value in adapted):
            raise ValueError("CAT16-adapted white point must be finite and positive")


# sRGB viewing preset: D65 white on the 0-100 XYZ scale, adapting
# luminance 64 / pi * 0.2 cd/m^2, Y_b = 20, Average surround, and full
# illumination discounting (D = 1) to keep the white point achromatic.
SRGB_VIEWING_CONDITIONS = ViewingConditions(
    xyz_white=(95.047, 100.0, 108.883),
    l_adapting=64.0 / math.pi * 0.2,
    y_background=20.0,
    surround=SURROUND_AVERAGE,
    discount_illuminant=True,
)


@dataclass(frozen=True)
class CAM16Correlates:
    """Correlates produced by the CAM16 forward model.

    Attributes:
        lightness: Lightness J, 0-100 for in-gamut colors.
        chroma: Chroma C.
        hue: Hue angle h in degrees, 0-360.
        saturation: Saturation s.
        brightness: Brightness Q.
        colorfulness: Colorfulness M.
        hue_quadrature: Hue quadrature H, 0-400.
    """

    lightness: float
    chroma: float
    hue: float
    saturation: float
    brightness: float
    colorfulness: float
    hue_quadrature: float


def _spow(base: float, exponent: float) -> float:
    """Raise base to exponent while preserving the sign of base."""
    if base < 0.0:
        return -math.pow(-base, exponent)
    return math.pow(base, exponent)


def _safe_divide(numerator: float, denominator: float) -> float:
    """Divide numerator by denominator, returning 0 for a zero denominator."""
    if denominator == 0.0:
        return 0.0
    return numerator / denominator


def _compress_channel(channel: float, f_l: float) -> float:
    """Apply CAM16 post-adaptation nonlinear compression to one channel."""
    scaled = _spow(f_l * channel / 100.0, 0.42)
    return 400.0 * scaled / (27.13 + abs(scaled)) + 0.1


def _hue_quadrature(hue: float) -> float:
    """Return CAM16 hue quadrature H using Li et al. (2017) Appendix A.

    Hue angles below the unique red hue at 20.14 degrees shift by 360
    degrees before interpolation of the Table A2 unique hue data.
    """
    if hue < 20.14:
        h_prime = hue + 360.0
        h_i, e_i, h_quad = 237.53, 1.2, 300.0
        h_next, e_next = 380.14, 0.8
    elif hue < 90.0:
        h_prime = hue
        h_i, e_i, h_quad = 20.14, 0.8, 0.0
        h_next, e_next = 90.0, 0.7
    elif hue < 164.25:
        h_prime = hue
        h_i, e_i, h_quad = 90.0, 0.7, 100.0
        h_next, e_next = 164.25, 1.0
    elif hue < 237.53:
        h_prime = hue
        h_i, e_i, h_quad = 164.25, 1.0, 200.0
        h_next, e_next = 237.53, 1.2
    else:
        h_prime = hue
        h_i, e_i, h_quad = 237.53, 1.2, 300.0
        h_next, e_next = 380.14, 0.8
    ratio = (h_prime - h_i) / e_i
    return h_quad + 100.0 * ratio / (ratio + (h_next - h_prime) / e_next)


def xyz_to_cam16(xyz: XYZ, conditions: ViewingConditions) -> CAM16Correlates:
    """Compute CAM16 appearance correlates from CIE XYZ.

    Implements the forward CAM16 model of Li et al. (2017).

    Args:
        xyz: CIE XYZ tristimulus values with Y in 0-100.
        conditions: Explicit viewing conditions.

    Returns:
        CAM16 appearance correlates (J, C, h, s, Q, M, H).
    """
    x_w, y_w, z_w = conditions.xyz_white
    surround = conditions.surround

    # Step 0: white point adaptation and viewing-condition parameters.
    r_w, g_w, b_w = _apply_cat16(x_w, y_w, z_w)
    if conditions.discount_illuminant:
        d = 1.0
    else:
        adaptation = surround.f * (
            1.0 - (1.0 / 3.6) * math.exp((-conditions.l_adapting - 42.0) / 92.0)
        )
        d = min(1.0, max(0.0, adaptation))

    n = conditions.y_background / y_w
    k = 1.0 / (5.0 * conditions.l_adapting + 1.0)
    k4 = k**4
    five_la = 5.0 * conditions.l_adapting
    f_l = 0.2 * k4 * five_la + 0.1 * (1.0 - k4) ** 2 * five_la ** (1.0 / 3.0)
    n_bb = n_cb = 0.725 * (1.0 / n) ** 0.2
    z = 1.48 + math.sqrt(n)

    r_d = d * y_w / r_w + 1.0 - d
    g_d = d * y_w / g_w + 1.0 - d
    b_d = d * y_w / b_w + 1.0 - d

    r_aw = _compress_channel(r_d * r_w, f_l)
    g_aw = _compress_channel(g_d * g_w, f_l)
    b_aw = _compress_channel(b_d * b_w, f_l)
    a_w = (2.0 * r_aw + g_aw + 0.05 * b_aw - 0.305) * n_bb

    # Steps 1-3: sharpen, adapt, and compress the stimulus.
    x, y, z_value = xyz
    r, g, b = _apply_cat16(x, y, z_value)
    r_a = _compress_channel(r_d * r, f_l)
    g_a = _compress_channel(g_d * g, f_l)
    b_a = _compress_channel(b_d * b, f_l)

    # Steps 4-6: opponent dimensions, hue, and achromatic response.
    a = r_a - 12.0 * g_a / 11.0 + b_a / 11.0
    b_opponent = (r_a + g_a - 2.0 * b_a) / 9.0
    hue = math.degrees(math.atan2(b_opponent, a)) % 360.0
    e_t = 0.25 * (math.cos(2.0 + math.radians(hue)) + 3.8)
    hue_quadrature = _hue_quadrature(hue)
    achromatic = (2.0 * r_a + g_a + 0.05 * b_a - 0.305) * n_bb

    # Steps 7-9: lightness, brightness, chroma, colorfulness, saturation.
    lightness = 100.0 * _spow(_safe_divide(achromatic, a_w), surround.c * z)
    brightness = (4.0 / surround.c) * math.sqrt(lightness / 100.0) * (a_w + 4.0) * _spow(f_l, 0.25)
    t = (
        (50000.0 / 13.0)
        * surround.n_c
        * n_cb
        * _safe_divide(e_t * math.hypot(a, b_opponent), r_a + g_a + 21.0 * b_a / 20.0)
    )
    chroma = _spow(t, 0.9) * _spow(lightness / 100.0, 0.5) * _spow(1.64 - 0.29**n, 0.73)
    colorfulness = chroma * _spow(f_l, 0.25)
    saturation = 100.0 * _spow(_safe_divide(colorfulness, brightness), 0.5)

    return CAM16Correlates(
        lightness=lightness,
        chroma=chroma,
        hue=hue,
        saturation=saturation,
        brightness=brightness,
        colorfulness=colorfulness,
        hue_quadrature=hue_quadrature,
    )


def xyz_to_cam16_ucs(xyz: XYZ, conditions: ViewingConditions) -> CAM16UCS:
    """Convert CIE XYZ to CAM16-UCS coordinates.

    Args:
        xyz: CIE XYZ tristimulus values with Y in 0-100.
        conditions: Explicit viewing conditions.

    Returns:
        CAM16-UCS triple (J', a', b').

    Raises:
        ValueError: If CAM16 colorfulness falls at or below -1 / 0.0228,
            where the CAM16-UCS colorfulness compression is undefined.
    """
    correlates = xyz_to_cam16(xyz, conditions)
    j_prime = ((1.0 + 100.0 * _UCS_C1) * correlates.lightness) / (
        1.0 + _UCS_C1 * correlates.lightness
    )
    scaled = _UCS_C2 * correlates.colorfulness
    if 1.0 + scaled <= 0.0:
        raise ValueError(
            "CAM16 colorfulness falls at or below -1 / 0.0228; "
            "CAM16-UCS colorfulness compression is undefined"
        )
    m_prime = (1.0 / _UCS_C2) * math.log1p(scaled)
    hue = math.radians(correlates.hue)
    return (
        j_prime,
        m_prime * math.cos(hue),
        m_prime * math.sin(hue),
    )


def rgb_to_cam16_ucs(rgb: RGB, conditions: ViewingConditions = SRGB_VIEWING_CONDITIONS) -> CAM16UCS:
    """Convert an sRGB color to CAM16-UCS coordinates.

    Args:
        rgb: RGB tuple of (red, green, blue) values (0-255).
        conditions: Viewing conditions; defaults to the sRGB preset.

    Returns:
        CAM16-UCS triple (J', a', b').

    Raises:
        ValueError: If rgb does not hold three channel values in 0-255,
            or if CAM16 colorfulness falls at or below -1 / 0.0228.
    """
    x, y, z = rgb_to_xyz(rgb)
    return xyz_to_cam16_ucs((x * 100.0, y * 100.0, z * 100.0), conditions)


def oklab_to_cam16_ucs(
    oklab: OKLab, conditions: ViewingConditions = SRGB_VIEWING_CONDITIONS
) -> CAM16UCS:
    """Convert OKLab to CAM16-UCS coordinates.

    Unlike converting through oklab_to_rgb and rgb_to_cam16_ucs, this
    path neither clamps nor rounds, so it suits cluster centroids that
    may sit outside the sRGB gamut. The supported domain covers every
    in-gamut color and moderate out-of-gamut values such as convex
    averages of in-gamut colors. Extremely distant coordinates can
    leave the CAM16-UCS domain.

    Args:
        oklab: OKLab tuple (L in 0-1). In-gamut colors and moderate
            out-of-gamut values are supported.
        conditions: Viewing conditions; defaults to the sRGB preset.

    Returns:
        CAM16-UCS triple (J', a', b').

    Raises:
        ValueError: If the input is so far outside the sRGB gamut that
            CAM16 colorfulness falls at or below -1 / 0.0228, where the
            CAM16-UCS colorfulness compression is undefined. Extreme
            inputs such as oklch(0, 0.5, 0) reach this region.
    """
    r, g, b = _oklab_to_linear_srgb(oklab)
    x, y, z = _linear_srgb_to_xyz(r, g, b)
    return xyz_to_cam16_ucs((x * 100.0, y * 100.0, z * 100.0), conditions)


def delta_e_cam16_ucs(ucs1: CAM16UCS, ucs2: CAM16UCS) -> float:
    """Compute the Euclidean CAM16-UCS color difference.

    Args:
        ucs1: First CAM16-UCS triple (J', a', b').
        ucs2: Second CAM16-UCS triple (J', a', b').

    Returns:
        Euclidean difference in CAM16-UCS units (Eq. A4); black to white
        is approximately 100. The power-law correction in Eq. A5 is not
        applied.
    """
    return math.dist(ucs1, ucs2)
