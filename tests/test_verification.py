"""Tests for on-demand source verification against published reference data."""

from color_analysis_tool import verification
from color_analysis_tool.verification import format_verification_report, verify_sources


class TestVerifySources:
    def test_all_reference_checks_pass(self):
        results = verify_sources()
        assert [result.method for result in results] == [
            "CIEDE2000 pairs",
            "OKLab reference colors",
            "WCAG relative luminance and contrast",
            "APCA contrast",
        ]
        for result in results:
            assert result.ok is True
            assert result.passed == result.total
            assert result.failures == ()

    def test_sources_report_versions_used(self):
        sources = {result.method: result.source for result in verify_sources()}
        assert "Sharma, Wu, and Dalal (2005)" in sources["CIEDE2000 pairs"]
        assert "matrices revised 2021-01-25" in sources["OKLab reference colors"]
        assert "WCAG 2.2" in sources["WCAG relative luminance and contrast"]
        assert "0.0.98G-4g" in sources["APCA contrast"]

    def test_detects_ciede2000_failure(self, monkeypatch):
        monkeypatch.setattr(verification, "delta_e_ciede2000", lambda lab1, lab2: -1.0)
        result = verify_sources()[0]
        assert result.ok is False
        assert result.passed == 0
        assert len(result.failures) == result.total
        assert "pair 1" in result.failures[0]

    def test_detects_oklab_failure(self, monkeypatch):
        monkeypatch.setattr(verification, "rgb_to_oklab", lambda rgb: (-1.0, -1.0, -1.0))
        result = verify_sources()[1]
        assert result.ok is False
        assert len(result.failures) == result.total
        assert "red" in result.failures[0]

    def test_detects_wcag_luminance_failure(self, monkeypatch):
        monkeypatch.setattr(verification, "relative_luminance", lambda rgb: -1.0)
        result = verify_sources()[2]
        assert result.ok is False
        assert any("relative luminance" in failure for failure in result.failures)

    def test_detects_wcag_contrast_failure(self, monkeypatch):
        monkeypatch.setattr(verification, "wcag_contrast", lambda rgb1, rgb2: -1.0)
        result = verify_sources()[2]
        assert result.ok is False
        assert any("contrast of" in failure for failure in result.failures)

    def test_detects_apca_failure(self, monkeypatch):
        monkeypatch.setattr(verification, "apca_contrast", lambda text, background: 0.0)
        result = verify_sources()[3]
        assert result.ok is False
        assert len(result.failures) == 2

    def test_rejects_nan_ciede2000_result(self, monkeypatch):
        monkeypatch.setattr(verification, "delta_e_ciede2000", lambda lab1, lab2: float("nan"))
        result = verify_sources()[0]
        assert result.ok is False
        assert result.passed == 0
        assert len(result.failures) == result.total
        assert "pair 1" in result.failures[0]

    def test_rejects_nan_oklab_result(self, monkeypatch):
        monkeypatch.setattr(verification, "rgb_to_oklab", lambda rgb: (float("nan"), 0.0, 0.0))
        result = verify_sources()[1]
        assert result.ok is False
        assert result.passed == 0
        assert len(result.failures) == result.total
        assert "red" in result.failures[0]

    def test_rejects_nan_wcag_luminance_result(self, monkeypatch):
        monkeypatch.setattr(verification, "relative_luminance", lambda rgb: float("nan"))
        result = verify_sources()[2]
        assert result.ok is False
        assert any("relative luminance" in failure for failure in result.failures)

    def test_rejects_nan_wcag_contrast_result(self, monkeypatch):
        monkeypatch.setattr(verification, "wcag_contrast", lambda rgb1, rgb2: float("nan"))
        result = verify_sources()[2]
        assert result.ok is False
        assert any("contrast of" in failure for failure in result.failures)

    def test_rejects_nan_apca_result(self, monkeypatch):
        monkeypatch.setattr(verification, "apca_contrast", lambda text, background: float("nan"))
        result = verify_sources()[3]
        assert result.ok is False
        assert result.passed == 0
        assert len(result.failures) == result.total


class TestFormatVerificationReport:
    def test_success_report_lists_each_source(self):
        report = format_verification_report(verify_sources())
        assert "Source verification" in report
        assert "CIEDE2000 pairs: 34/34 passed" in report
        assert "Source: Sharma, Wu, and Dalal (2005), Table 1" in report
        assert "Ottosson (2020, December 23), matrices revised 2021-01-25" in report
        assert "WCAG 2.2 (W3C Recommendation)" in report
        assert "APCA-W3 0.0.98G-4g" in report
        assert "All reference checks passed." in report

    def test_failure_report_shows_failed_cases(self, monkeypatch):
        monkeypatch.setattr(verification, "delta_e_ciede2000", lambda lab1, lab2: -1.0)
        report = format_verification_report(verify_sources())
        assert "CIEDE2000 pairs: 0/34 passed" in report
        assert "FAIL pair 1: expected 2.0425, got -1.0000" in report
        assert "Reference verification failed." in report
        assert "All reference checks passed." not in report

    def test_empty_results_report(self):
        report = format_verification_report([])
        assert "No reference checks were run." in report
        assert "All reference checks passed." not in report
        assert "Reference verification failed." not in report
