"""Tests for CAM16, CAM16-UCS, and selectable color distance."""

import math
import warnings
from dataclasses import FrozenInstanceError, replace

import pytest

from color_analysis_tool.color_spaces import (
    DEFAULT_DISTANCE,
    SRGB_VIEWING_CONDITIONS,
    SURROUND_AVERAGE,
    SURROUND_DARK,
    SURROUND_DIM,
    VALID_DISTANCE_METRICS,
    CAM16Correlates,
    DistanceMetric,
    Surround,
    ViewingConditions,
    color_distance,
    delta_e_cam16_ucs,
    delta_e_ciede2000,
    get_distance_metric,
    oklab_to_cam16_ucs,
    oklab_to_lab,
    oklch_to_oklab,
    rgb_to_cam16_ucs,
    rgb_to_lab,
    rgb_to_oklab,
    rgb_to_xyz,
    xyz_to_cam16,
    xyz_to_cam16_ucs,
)
from color_analysis_tool.color_spaces.cam16 import _hue_quadrature, _safe_divide, _spow

# Reference values computed with colour-science 0.4.7
# (colour.XYZ_to_CAM16 and colour.XYZ_to_CAM16UCS) using the sRGB viewing
# conditions: XYZ_w=(95.047, 100.0, 108.883), L_A=64/pi*0.2,
# Y_b=20.0, Average surround, discount_illuminant=True. Input XYZ is
# rgb_to_xyz(rgb) * 100. Hue quadrature H follows Appendix A of
# Li et al. (2017), which differs from colour-science special-case wrap
# formulas for h < 20.14 and h >= 237.53 (blue and magenta here).
# Each case is (name, rgb, correlates, UCS) where correlates are
# (J, C, h, s, Q, M, H) and UCS are (J', a', b').
_RGB_REFERENCES = [
    (
        "black",
        (0, 0, 0),
        (
            3.255705270644763e-22,
            6.218990321365362e-24,
            180.0,
            1.4188142176267433e-05,
            2.2333736189033699e-10,
            4.495856547459022e-24,
            224.72850974748135,
        ),
        (5.5346989600960975e-22, -4.495856547459021e-24, 5.505836330271361e-40),
    ),
    (
        "white",
        (255, 255, 255),
        (
            100.00000451814999,
            8.24356644418975e-05,
            162.53789751092756,
            0.06938800936906821,
            123.77668590281633,
            5.959470952253733e-05,
            198.37465316710393,
        ),
        (100.00000265773524, -5.684828684452555e-05, 1.7882864989991857e-05),
    ),
    (
        "gray",
        (128, 128, 128),
        (
            43.04246172403584,
            5.406334297250958e-05,
            162.5378976392552,
            0.06937516591216684,
            81.2058640138565,
            3.908368109939694e-05,
            198.37465328977754,
        ),
        (56.23018563911245, -3.7282518078666725e-05, 1.1728026807463577e-05),
    ),
    (
        "red",
        (255, 0, 0),
        (
            46.04476932759942,
            113.5235686031752,
            27.249571075330874,
            98.84957442992469,
            83.99027270420845,
            82.06889749322605,
            9.019511542926594,
        ),
        (59.1963363053781, 41.125776189814566, 21.180777030065975),
    ),
    (
        "green",
        (0, 255, 0),
        (
            79.09997373853844,
            107.05832567827692,
            141.5073564123887,
            83.84805650873095,
            110.0847119074214,
            77.39501906074834,
            176.38957442010206,
        ),
        (86.54822119179691, -34.90851599594561, 27.76017027455803),
    ),
    (
        "blue",
        (0, 0, 255),
        (
            25.056094211499317,
            85.92610968940753,
            283.09540844950226,
            100.12928002689038,
            61.95773420426275,
            62.11803570711963,
            323.839722253471109,
        ),
        (36.239259974939195, 8.767130931909128, -37.688181950980365),
    ),
    (
        "yellow",
        (255, 255, 0),
        (
            94.69085104681308,
            74.94363675996625,
            109.8454830242925,
            67.06829085499673,
            120.44613000968509,
            54.178543880369254,
            134.25849690779808,
        ),
        (96.80717215081208, -11.976698767693374, 33.183884529439304),
    ),
    (
        "cyan",
        (0, 255, 255),
        (
            85.05155027870607,
            57.3795835380868,
            196.07175992855747,
            60.2816317125773,
            114.15106234908893,
            41.48107056123265,
            247.9457876951773,
        ),
        (90.6300510614801, -28.054396716413464, -8.082508172937253),
    ),
    (
        "magenta",
        (255, 0, 255),
        (
            54.87025062820714,
            107.13733800673826,
            335.14048446374846,
            91.91006044757006,
            91.68690492610784,
            77.45213895897724,
            359.118543799712370,
        ),
        (67.39396125407912, 40.486891380107195, -18.758629158801018),
    ),
    (
        "teal",
        (42, 157, 143),
        (
            46.82036765720959,
            40.40117006358578,
            184.39779737554917,
            58.72393219504759,
            84.6947031900041,
            29.206970194399577,
            231.2734376121274,
        ),
        (59.94733211078553, -22.31904268109028, -1.7164936495482976),
    ),
]


def _scale_xyz(rgb):
    """Return rgb_to_xyz(rgb) on the 0-100 XYZ scale used by CAM16."""
    return tuple(component * 100.0 for component in rgb_to_xyz(rgb))


def _assert_correlates(actual, expected):
    """Compare all CAM16 correlate fields against expected values."""
    values = (
        actual.lightness,
        actual.chroma,
        actual.hue,
        actual.saturation,
        actual.brightness,
        actual.colorfulness,
        actual.hue_quadrature,
    )
    assert values == pytest.approx(expected, rel=1e-7, abs=1e-9)


class TestSurround:
    def test_constants_match_ciecam02_values(self):
        assert (SURROUND_AVERAGE.f, SURROUND_AVERAGE.c, SURROUND_AVERAGE.n_c) == (
            1.0,
            0.69,
            1.0,
        )
        assert (SURROUND_DIM.f, SURROUND_DIM.c, SURROUND_DIM.n_c) == (0.9, 0.59, 0.9)
        assert (SURROUND_DARK.f, SURROUND_DARK.c, SURROUND_DARK.n_c) == (
            0.8,
            0.525,
            0.8,
        )

    @pytest.mark.parametrize(
        "values",
        [
            (0.0, 0.69, 1.0),
            (1.0, -0.1, 1.0),
            (1.0, 0.69, math.inf),
            (math.nan, 0.69, 1.0),
        ],
    )
    def test_rejects_nonpositive_or_nonfinite_factors(self, values):
        with pytest.raises(ValueError, match="Surround factors must be finite and positive"):
            Surround(*values)

    def test_frozen(self):
        with pytest.raises(FrozenInstanceError):
            SURROUND_AVERAGE.c = 0.5


class TestViewingConditions:
    def test_srgb_preset(self):
        conditions = SRGB_VIEWING_CONDITIONS
        assert conditions.xyz_white == (95.047, 100.0, 108.883)
        assert conditions.l_adapting == pytest.approx(64 / math.pi * 0.2)
        assert conditions.y_background == 20.0
        assert conditions.surround is SURROUND_AVERAGE
        assert conditions.discount_illuminant is True

    def test_defaults(self):
        conditions = ViewingConditions((95.047, 100.0, 108.883), 4.0)
        assert conditions.y_background == 20.0
        assert conditions.surround is SURROUND_AVERAGE
        assert conditions.discount_illuminant is False

    @pytest.mark.parametrize(
        "xyz_white,l_adapting,y_background",
        [
            ((0.0, 100.0, 108.883), 4.0, 20.0),
            ((95.047, math.nan, 108.883), 4.0, 20.0),
            ((95.047, 100.0, 108.883), 0.0, 20.0),
            ((95.047, 100.0, 108.883), math.inf, 20.0),
            ((95.047, 100.0, 108.883), 4.0, 0.0),
            ((95.047, 100.0, 108.883), 4.0, math.nan),
        ],
    )
    def test_rejects_nonpositive_or_nonfinite_conditions(self, xyz_white, l_adapting, y_background):
        with pytest.raises(ValueError, match="Viewing conditions must be finite and positive"):
            ViewingConditions(xyz_white, l_adapting, y_background=y_background)

    def test_rejects_wrong_length_white_point(self):
        with pytest.raises(ValueError, match="xyz_white must contain three"):
            ViewingConditions((95.047, 100.0), 4.0)

    def test_rejects_negative_adapted_white_point(self):
        # Raw XYZ values are positive, but CAT16 makes r_w negative
        with pytest.raises(ValueError, match="CAT16-adapted white point"):
            ViewingConditions((1.0, 1.0, 21.0), 4.0)

    def test_rejects_nonfinite_adapted_white_point(self):
        # Raw XYZ values are finite and positive, but a CAT16 row overflows
        with pytest.raises(ValueError, match="CAT16-adapted white point"):
            ViewingConditions((1.7e308, 1.7e308, 1.7e308), 4.0)

    def test_frozen(self):
        conditions = ViewingConditions((95.047, 100.0, 108.883), 4.0)
        with pytest.raises(FrozenInstanceError):
            conditions.l_adapting = 5.0


class TestCam16Reference:
    @pytest.mark.parametrize(
        "name,rgb,expected,_ucs",
        _RGB_REFERENCES,
        ids=[case[0] for case in _RGB_REFERENCES],
    )
    def test_reference_correlates(self, name, rgb, expected, _ucs):
        xyz = _scale_xyz(rgb)
        _assert_correlates(xyz_to_cam16(xyz, SRGB_VIEWING_CONDITIONS), expected)

    def test_returns_frozen_correlates_dataclass(self):
        spec = xyz_to_cam16(_scale_xyz((255, 0, 0)), SRGB_VIEWING_CONDITIONS)
        assert isinstance(spec, CAM16Correlates)
        with pytest.raises(FrozenInstanceError):
            spec.lightness = 0.0

    def test_standard_reference_case_with_custom_conditions(self):
        conditions = ViewingConditions(
            xyz_white=(95.05, 100.00, 108.88),
            l_adapting=318.31,
            y_background=20.0,
            surround=SURROUND_AVERAGE,
            discount_illuminant=False,
        )
        xyz = (19.01, 20.00, 21.78)
        _assert_correlates(
            xyz_to_cam16(xyz, conditions),
            (
                41.73120790512664,
                0.10335573870906986,
                217.067959767393,
                2.3450150729795514,
                195.37170899282242,
                0.10743677233590453,
                275.5949861452017,
            ),
        )
        assert xyz_to_cam16_ucs(xyz, conditions) == pytest.approx(
            (54.90445024274004, -0.08562124562629803, -0.06467960477996716),
            rel=1e-7,
            abs=1e-9,
        )


class TestViewingConditionVariants:
    @pytest.mark.parametrize(
        "surround,expected_spec,expected_ucs",
        [
            (
                SURROUND_DARK,
                (
                    55.42735347174269,
                    101.89173171720735,
                    27.249571075330874,
                    77.9866750033429,
                    121.11298251355271,
                    73.65996496231438,
                    9.019511542926594,
                ),
                (67.88694501840091, 38.43105316453316, 19.792928997901512),
            ),
            (
                SURROUND_DIM,
                (
                    51.52224170125894,
                    109.22235030684361,
                    27.249571075330874,
                    87.17368274716108,
                    103.90424595273103,
                    78.95944411890926,
                    9.019511542926594,
                ),
                (64.37176679815785, 40.15088833312522, 20.678686024499253),
            ),
        ],
    )
    def test_surround_changes_red(self, surround, expected_spec, expected_ucs):
        conditions = replace(SRGB_VIEWING_CONDITIONS, surround=surround)
        xyz = _scale_xyz((255, 0, 0))
        _assert_correlates(xyz_to_cam16(xyz, conditions), expected_spec)
        assert xyz_to_cam16_ucs(xyz, conditions) == pytest.approx(expected_ucs, rel=1e-7, abs=1e-9)

    def test_no_discount_red(self):
        conditions = replace(SRGB_VIEWING_CONDITIONS, discount_illuminant=False)
        xyz = _scale_xyz((255, 0, 0))
        _assert_correlates(
            xyz_to_cam16(xyz, conditions),
            (
                46.02956607465091,
                112.39661083917849,
                27.39293397882801,
                98.39313080541136,
                83.92980631513296,
                81.25419282572271,
                9.2037793246801,
            ),
        )
        assert xyz_to_cam16_ucs(xyz, conditions) == pytest.approx(
            (59.18155367872043, 40.81989464033446, 21.15263732105907),
            rel=1e-7,
            abs=1e-9,
        )

    def test_no_discount_gray(self):
        conditions = replace(SRGB_VIEWING_CONDITIONS, discount_illuminant=False)
        xyz = _scale_xyz((128, 128, 128))
        _assert_correlates(
            xyz_to_cam16(xyz, conditions),
            (
                43.04209455272135,
                2.027482430038449,
                209.48370235211564,
                13.438555596920853,
                81.16045612182542,
                1.4657154436518334,
                265.9329429446313,
            ),
        )
        assert xyz_to_cam16_ucs(xyz, conditions) == pytest.approx(
            (56.229817030471786, -1.2550432110690417, -0.7095980926605963),
            rel=1e-7,
            abs=1e-9,
        )

    def test_high_adapting_luminance_no_discount(self):
        conditions = replace(SRGB_VIEWING_CONDITIONS, l_adapting=318.31, discount_illuminant=False)
        xyz = _scale_xyz((255, 0, 0))
        _assert_correlates(
            xyz_to_cam16(xyz, conditions),
            (
                46.501911064294845,
                114.2387310190349,
                27.401911687750317,
                75.88091638437699,
                206.2370051023393,
                118.74948299660933,
                9.21532177630067,
            ),
        )
        assert xyz_to_cam16_ucs(xyz, conditions) == pytest.approx(
            (59.63972160083266, 51.0233713597407, 26.450163478818595),
            rel=1e-7,
            abs=1e-9,
        )


class TestCam16Ucs:
    @pytest.mark.parametrize(
        "name,rgb,_expected,expected_ucs",
        _RGB_REFERENCES,
        ids=[case[0] for case in _RGB_REFERENCES],
    )
    def test_reference_ucs(self, name, rgb, _expected, expected_ucs):
        assert rgb_to_cam16_ucs(rgb) == pytest.approx(expected_ucs, rel=1e-7, abs=1e-9)

    def test_default_conditions_match_srgb_preset(self):
        rgb = (42, 157, 143)
        assert rgb_to_cam16_ucs(rgb) == rgb_to_cam16_ucs(rgb, SRGB_VIEWING_CONDITIONS)

    def test_black_near_origin(self):
        j_prime, a_prime, b_prime = rgb_to_cam16_ucs((0, 0, 0))
        assert j_prime == pytest.approx(0.0, abs=1e-12)
        assert a_prime == pytest.approx(0.0, abs=1e-12)
        assert b_prime == pytest.approx(0.0, abs=1e-12)

    def test_white_near_ucs_endpoint(self):
        j_prime, a_prime, b_prime = rgb_to_cam16_ucs((255, 255, 255))
        assert j_prime == pytest.approx(100.0, abs=1e-3)
        assert a_prime == pytest.approx(0.0, abs=1e-3)
        assert b_prime == pytest.approx(0.0, abs=1e-3)

    def test_gray_is_achromatic(self):
        j_prime, a_prime, b_prime = rgb_to_cam16_ucs((128, 128, 128))
        assert 30.0 < j_prime < 70.0
        assert a_prime == pytest.approx(0.0, abs=1e-3)
        assert b_prime == pytest.approx(0.0, abs=1e-3)

    def test_surround_changes_result(self):
        average = rgb_to_cam16_ucs((255, 0, 0))
        dark = rgb_to_cam16_ucs(
            (255, 0, 0), replace(SRGB_VIEWING_CONDITIONS, surround=SURROUND_DARK)
        )
        assert dark != average

    def test_matches_rgb_to_cam16_ucs_for_in_gamut_oklab(self):
        rgb_colors = [
            (255, 0, 0),
            (0, 255, 0),
            (0, 0, 255),
            (255, 255, 255),
            (0, 0, 0),
            (128, 128, 128),
            (18, 52, 86),
        ]
        for rgb in rgb_colors:
            via_oklab = oklab_to_cam16_ucs(rgb_to_oklab(rgb))
            assert via_oklab == pytest.approx(rgb_to_cam16_ucs(rgb), abs=1e-3)

    def test_out_of_gamut_oklab_is_not_clamped(self):
        oklab = oklch_to_oklab((0.65, 0.5, 140.0))
        expected = (61.443422693265134, -53.97772167833532, 60.947115448273244)
        assert oklab_to_cam16_ucs(oklab) == pytest.approx(expected, rel=1e-7, abs=1e-9)

    def test_extreme_out_of_gamut_oklab_raises(self):
        # Documented domain edge: oklch(0, 0.5, 0) is far outside sRGB and
        # pushes CAM16 colorfulness past the log1p domain.
        with pytest.raises(ValueError, match="CAM16-UCS"):
            oklab_to_cam16_ucs(oklch_to_oklab((0.0, 0.5, 0.0)))


class TestDeltaECam16Ucs:
    def test_zero_for_identical_colors(self):
        ucs = rgb_to_cam16_ucs((255, 0, 0))
        assert delta_e_cam16_ucs(ucs, ucs) == 0.0

    def test_symmetric(self):
        first = rgb_to_cam16_ucs((255, 0, 0))
        second = rgb_to_cam16_ucs((0, 0, 255))
        assert delta_e_cam16_ucs(first, second) == pytest.approx(
            delta_e_cam16_ucs(second, first), abs=1e-12
        )

    def test_black_to_white_is_about_100(self):
        distance = delta_e_cam16_ucs(rgb_to_cam16_ucs((0, 0, 0)), rgb_to_cam16_ucs((255, 255, 255)))
        assert distance == pytest.approx(100.0, abs=1e-3)

    def test_green_pair_distance(self):
        first = rgb_to_cam16_ucs((0, 255, 0))
        second = rgb_to_cam16_ucs((0, 247, 0))
        assert delta_e_cam16_ucs(first, second) == pytest.approx(2.271017533827825, rel=1e-7)


class TestCam16NumericalHelpers:
    def test_spow_handles_negative_and_zero(self):
        assert _spow(8.0, 1.0 / 3.0) == pytest.approx(2.0)
        assert _spow(-8.0, 1.0 / 3.0) == pytest.approx(-2.0)
        assert _spow(0.0, 0.42) == 0.0

    def test_safe_divide_returns_zero_for_zero_denominator(self):
        assert _safe_divide(1.0, 2.0) == 0.5
        assert _safe_divide(1.0, 0.0) == 0.0
        assert _safe_divide(0.0, 0.0) == 0.0

    @pytest.mark.parametrize(
        "hue,expected",
        [
            (0.0, 380.21351847000267),
            (10.0, 389.7007042253521),
            (20.14, 0.0),
            (50.0, 39.51079354277721),
            (120.0, 149.20049200492005),
            (200.0, 253.33830660201417),
            (237.53, 300.0),
            (300.0, 334.19640902123933),
        ],
    )
    def test_hue_quadrature_values(self, hue, expected):
        assert _hue_quadrature(hue) == pytest.approx(expected, rel=1e-7, abs=1e-9)


class TestDistanceMetric:
    def test_constants(self):
        assert DEFAULT_DISTANCE == "ciede2000"
        assert VALID_DISTANCE_METRICS == ("ciede2000", "cam16_ucs")

    def test_default_metric_is_ciede2000(self):
        metric = get_distance_metric()
        assert isinstance(metric, DistanceMetric)
        assert metric.name == "ciede2000"
        rgb = (42, 157, 143)
        assert metric.from_rgb(rgb) == rgb_to_lab(rgb)
        oklab = rgb_to_oklab(rgb)
        assert metric.from_oklab(oklab) == oklab_to_lab(oklab)
        first = rgb_to_lab((255, 0, 0))
        second = rgb_to_lab((0, 0, 255))
        assert metric.delta(first, second) == pytest.approx(
            delta_e_ciede2000(first, second), abs=1e-12
        )

    def test_cam16_ucs_metric(self):
        metric = get_distance_metric("cam16_ucs")
        assert metric.name == "cam16_ucs"
        rgb = (255, 0, 0)
        assert metric.from_rgb(rgb) == pytest.approx(rgb_to_cam16_ucs(rgb), abs=1e-12)
        oklab = rgb_to_oklab(rgb)
        assert metric.from_oklab(oklab) == pytest.approx(oklab_to_cam16_ucs(oklab), abs=1e-12)
        first = metric.from_rgb((0, 255, 0))
        second = metric.from_rgb((0, 247, 0))
        assert metric.delta(first, second) == pytest.approx(2.271017534481689, rel=1e-6)

    def test_cam16_metric_binds_conditions(self):
        dark = replace(SRGB_VIEWING_CONDITIONS, surround=SURROUND_DARK)
        metric = get_distance_metric("cam16_ucs", dark)
        rgb = (255, 0, 0)
        oklab = rgb_to_oklab(rgb)
        assert metric.from_rgb(rgb) == pytest.approx(rgb_to_cam16_ucs(rgb, dark), abs=1e-12)
        assert metric.from_oklab(oklab) == pytest.approx(oklab_to_cam16_ucs(oklab, dark), abs=1e-12)
        assert metric.from_rgb(rgb) != pytest.approx(rgb_to_cam16_ucs(rgb), abs=1e-3)

    def test_unknown_metric_raises(self):
        with pytest.raises(ValueError, match="distance must be one of"):
            get_distance_metric("ciede76")

    def test_color_distance_defaults_to_ciede2000(self):
        rgb1, rgb2 = (255, 0, 0), (0, 0, 255)
        expected = delta_e_ciede2000(rgb_to_lab(rgb1), rgb_to_lab(rgb2))
        assert color_distance(rgb1, rgb2) == pytest.approx(expected, abs=1e-12)
        assert color_distance(rgb1, rgb2, distance="ciede2000") == pytest.approx(expected)

    def test_color_distance_cam16_ucs(self):
        rgb1, rgb2 = (0, 255, 0), (0, 247, 0)
        expected = delta_e_cam16_ucs(rgb_to_cam16_ucs(rgb1), rgb_to_cam16_ucs(rgb2))
        actual = color_distance(rgb1, rgb2, distance="cam16_ucs")
        assert actual == pytest.approx(expected, abs=1e-12)
        assert actual == pytest.approx(2.271017533827825, rel=1e-7)

    def test_color_distance_cam16_conditions(self):
        rgb1, rgb2 = (255, 0, 0), (0, 255, 0)
        dark = replace(SRGB_VIEWING_CONDITIONS, surround=SURROUND_DARK)
        average_distance = color_distance(rgb1, rgb2, distance="cam16_ucs")
        dark_distance = color_distance(rgb1, rgb2, distance="cam16_ucs", conditions=dark)
        expected = delta_e_cam16_ucs(rgb_to_cam16_ucs(rgb1, dark), rgb_to_cam16_ucs(rgb2, dark))
        assert dark_distance == pytest.approx(expected, abs=1e-12)
        assert dark_distance != average_distance

    def test_ciede2000_ignores_conditions(self):
        dark = replace(SRGB_VIEWING_CONDITIONS, surround=SURROUND_DARK)
        assert color_distance((255, 0, 0), (0, 255, 0), conditions=dark) == color_distance(
            (255, 0, 0), (0, 255, 0)
        )

    def test_color_distance_unknown_metric_raises(self):
        with pytest.raises(ValueError, match="distance must be one of"):
            color_distance((255, 0, 0), (0, 255, 0), distance="unknown")


class TestColourScienceParity:
    """Live cross-check against a locally installed colour-science.

    colour-science and numpy are not development dependencies, so this
    test is skipped in CI, where the pinned 0.4.7 reference values cover
    regression.
    """

    def test_matches_installed_colour_science(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            colour = pytest.importorskip("colour")
            numpy = pytest.importorskip("numpy")
            xyz_w = numpy.array(SRGB_VIEWING_CONDITIONS.xyz_white)
            surround = colour.VIEWING_CONDITIONS_CAM16["Average"]
            rng_colors = [
                (0, 0, 0),
                (128, 128, 128),
                (255, 255, 255),
                (255, 0, 0),
                (0, 255, 0),
                (0, 0, 255),
                (42, 157, 143),
            ]
            for rgb in rng_colors:
                xyz = _scale_xyz(rgb)
                expected = colour.XYZ_to_CAM16UCS(
                    numpy.array(xyz) / 100.0,
                    XYZ_w=xyz_w / 100.0,
                    L_A=SRGB_VIEWING_CONDITIONS.l_adapting,
                    Y_b=SRGB_VIEWING_CONDITIONS.y_background,
                    surround=surround,
                    discount_illuminant=True,
                )
                assert rgb_to_cam16_ucs(rgb) == pytest.approx(
                    tuple(float(component) for component in expected),
                    rel=1e-9,
                    abs=1e-9,
                )
            xyz = _scale_xyz((255, 0, 0))
            expected_spec = colour.XYZ_to_CAM16(
                numpy.array(xyz),
                xyz_w,
                SRGB_VIEWING_CONDITIONS.l_adapting,
                SRGB_VIEWING_CONDITIONS.y_background,
                surround,
                discount_illuminant=True,
            )
            actual_spec = xyz_to_cam16(xyz, SRGB_VIEWING_CONDITIONS)
            actual_values = (
                actual_spec.lightness,
                actual_spec.chroma,
                actual_spec.hue,
                actual_spec.saturation,
                actual_spec.brightness,
                actual_spec.colorfulness,
                actual_spec.hue_quadrature,
            )
            expected_values = (
                float(expected_spec.J),
                float(expected_spec.C),
                float(expected_spec.h),
                float(expected_spec.s),
                float(expected_spec.Q),
                float(expected_spec.M),
                float(expected_spec.H),
            )
            assert actual_values == pytest.approx(expected_values, rel=1e-9, abs=1e-9)
