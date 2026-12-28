"""Tests for WCAG 2.2 and APCA contrast metrics."""

import pytest

from color_analysis_tool.accessibility import (
    APCA_STATUS,
    WCAG_AA_LARGE,
    WCAG_AA_NORMAL,
    WCAG_AAA_LARGE,
    WCAG_AAA_NORMAL,
    WCAG_NON_TEXT,
    WCAG_SCOPE_NORMAL_TEXT,
    ContrastReport,
    apca_contrast,
    contrast_against,
    contrast_report,
    wcag_contrast,
)
from color_analysis_tool.verification import APCA_REFERENCE_CASES, WCAG_CONTRAST_REFERENCES

WHITE = (255, 255, 255)
BLACK = (0, 0, 0)


class TestWcagContrast:
    def test_threshold_and_scope_constants(self):
        assert WCAG_AA_NORMAL == 4.5
        assert WCAG_AAA_NORMAL == 7.0
        assert WCAG_AA_LARGE == 3.0
        assert WCAG_AAA_LARGE == 4.5
        assert WCAG_NON_TEXT == 3.0
        assert WCAG_SCOPE_NORMAL_TEXT == "normal_text"

    @pytest.mark.parametrize(
        "name,rgb1,rgb2,expected,tolerance",
        WCAG_CONTRAST_REFERENCES,
        ids=[case[0] for case in WCAG_CONTRAST_REFERENCES],
    )
    def test_reference_contrast_ratios(self, name, rgb1, rgb2, expected, tolerance):
        assert wcag_contrast(rgb1, rgb2) == pytest.approx(expected, abs=tolerance)

    def test_symmetry(self):
        assert wcag_contrast((18, 52, 86), WHITE) == pytest.approx(
            wcag_contrast(WHITE, (18, 52, 86)), abs=1e-12
        )

    def test_ratio_bounded(self):
        for rgb in [(255, 0, 0), (0, 255, 0), (18, 52, 86)]:
            ratio = wcag_contrast(rgb, WHITE)
            assert 1.0 <= ratio <= 21.0


class TestApcaContrast:
    @pytest.mark.parametrize(
        "name,text,background,expected,tolerance",
        APCA_REFERENCE_CASES,
        ids=[case[0] for case in APCA_REFERENCE_CASES],
    )
    def test_reference_contrast_cases(self, name, text, background, expected, tolerance):
        assert apca_contrast(text, background) == pytest.approx(expected, abs=tolerance)

    def test_polarity_flips_with_swap(self):
        dark_on_light = apca_contrast(BLACK, WHITE)
        light_on_dark = apca_contrast(WHITE, BLACK)
        assert dark_on_light > 0
        assert light_on_dark < 0

    def test_status_label_is_experimental(self):
        assert APCA_STATUS == "experimental"


class TestContrastAgainst:
    def test_fields(self):
        result = contrast_against(BLACK, WHITE)
        assert result.background == WHITE
        assert result.wcag_ratio == pytest.approx(21.0, abs=0.01)
        assert result.wcag_aa is True
        assert result.wcag_aaa is True

    def test_aa_boundary(self):
        # #767676 on white: just above 4.5
        assert contrast_against((118, 118, 118), WHITE).wcag_aa is True
        # #787878 on white: just below 4.5
        assert contrast_against((120, 120, 120), WHITE).wcag_aa is False

    def test_aaa_boundary(self):
        # White on black passes AAA; mid gray does not
        assert contrast_against(WHITE, BLACK).wcag_aaa is True
        assert contrast_against((128, 128, 128), WHITE).wcag_aaa is False

    def test_ratio_never_rounds_across_aa_threshold(self):
        # Exact ratio is 4.4986: rounds to 4.50 at two decimals, but the
        # stored value must stay below AA when the verdict is false
        result = contrast_against((0, 126, 183), WHITE)
        assert result.wcag_aa is False
        assert result.wcag_ratio == 4.49

    def test_ratio_never_rounds_across_aaa_threshold(self):
        # Exact ratio is 6.9986: rounds to 7.00 at two decimals, but the
        # stored value must stay below AAA when the verdict is false
        result = contrast_against((10, 75, 215), WHITE)
        assert result.wcag_aa is True
        assert result.wcag_aaa is False
        assert result.wcag_ratio == 6.99


class TestContrastReport:
    def test_structure(self):
        report = contrast_report((18, 52, 86), dominant=(255, 0, 0))
        assert isinstance(report, ContrastReport)
        assert report.on_white.background == WHITE
        assert report.on_black.background == BLACK
        assert report.vs_dominant is not None
        assert report.vs_dominant.background == (255, 0, 0)

    def test_dominant_color_has_no_vs_dominant(self):
        report = contrast_report((255, 0, 0), dominant=(255, 0, 0))
        assert report.vs_dominant is None

    def test_no_dominant(self):
        report = contrast_report((18, 52, 86))
        assert report.vs_dominant is None


class TestRgbValidation:
    BAD_RGB = [None, 42, (1, 2), (256, 0, 0), (True, 0, 0)]

    @pytest.mark.parametrize("bad", BAD_RGB)
    def test_wcag_contrast_rejects_first_arg(self, bad):
        with pytest.raises(ValueError, match="wcag_contrast"):
            wcag_contrast(bad, WHITE)

    @pytest.mark.parametrize("bad", BAD_RGB)
    def test_wcag_contrast_rejects_second_arg(self, bad):
        with pytest.raises(ValueError, match="wcag_contrast"):
            wcag_contrast(WHITE, bad)

    @pytest.mark.parametrize("bad", BAD_RGB)
    def test_apca_contrast_rejects_text(self, bad):
        with pytest.raises(ValueError, match="apca_contrast"):
            apca_contrast(bad, WHITE)

    @pytest.mark.parametrize("bad", BAD_RGB)
    def test_apca_contrast_rejects_background(self, bad):
        with pytest.raises(ValueError, match="apca_contrast"):
            apca_contrast(WHITE, bad)

    @pytest.mark.parametrize("bad", BAD_RGB)
    def test_contrast_against_rejects_first_arg(self, bad):
        with pytest.raises(ValueError, match="contrast_against"):
            contrast_against(bad, WHITE)

    @pytest.mark.parametrize("bad", BAD_RGB)
    def test_contrast_against_rejects_background(self, bad):
        with pytest.raises(ValueError, match="contrast_against"):
            contrast_against(WHITE, bad)

    @pytest.mark.parametrize("bad", BAD_RGB)
    def test_contrast_report_rejects_rgb(self, bad):
        with pytest.raises(ValueError, match="contrast_report"):
            contrast_report(bad)

    @pytest.mark.parametrize("bad", [42, (1, 2), (256, 0, 0), (True, 0, 0)])
    def test_contrast_report_rejects_dominant(self, bad):
        with pytest.raises(ValueError, match="contrast_report"):
            contrast_report(WHITE, dominant=bad)
