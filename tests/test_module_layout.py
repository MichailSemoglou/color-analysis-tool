"""Import contracts for the organized modules and their compatibility shims."""

from importlib.metadata import PackageNotFoundError

import color_analysis_tool
import color_analysis_tool._version as version_module
from color_analysis_tool import clustering as legacy_clustering
from color_analysis_tool import color_spaces, extractors
from color_analysis_tool import exporters as legacy_exporters
from color_analysis_tool.analyzer import BatchOutcome, BatchResult, OutputChecksum, RunConfiguration
from color_analysis_tool.analyzer import ColorConverter as AnalyzerColorConverter
from color_analysis_tool.analyzer import ColorHarmony as AnalyzerColorHarmony
from color_analysis_tool.analyzer import ImageLimitError as AnalyzerImageLimitError
from color_analysis_tool.color_spaces import cam16, core, distance
from color_analysis_tool.color_spaces.converter import ColorConverter
from color_analysis_tool.extractors import clustering
from color_analysis_tool.harmonics import ColorHarmony
from color_analysis_tool.io import exporters
from color_analysis_tool.provenance import ProfileRecord, TruncationRecord


def _missing_distribution(_name):
    raise PackageNotFoundError


def _missing_source():
    raise FileNotFoundError


def test_color_spaces_package_preserves_core_exports():
    assert color_spaces.rgb_to_oklab is core.rgb_to_oklab
    assert color_spaces.gamut_map_oklch is core.gamut_map_oklch


def test_color_spaces_package_preserves_cam16_and_distance_exports():
    assert color_spaces.xyz_to_cam16 is cam16.xyz_to_cam16
    assert color_spaces.rgb_to_cam16_ucs is cam16.rgb_to_cam16_ucs
    assert color_spaces.get_distance_metric is distance.get_distance_metric
    assert color_spaces.color_distance is distance.color_distance


def test_converter_and_harmony_paths_share_implementations():
    assert AnalyzerColorConverter is ColorConverter
    assert AnalyzerColorHarmony is ColorHarmony


def test_extractors_and_legacy_clustering_share_implementation():
    assert legacy_clustering.extract_palette is clustering.extract_palette
    assert legacy_clustering._fit_kmeans is clustering._fit_kmeans


def test_extractors_package_and_legacy_shim_export_max_k():
    assert extractors.MAX_K is clustering.MAX_K
    assert legacy_clustering.MAX_K is clustering.MAX_K
    assert "MAX_K" in extractors.__all__
    assert "MAX_K" in legacy_clustering.__all__


def test_io_and_legacy_exporters_share_implementation():
    assert legacy_exporters.save_analysis is exporters.save_analysis
    assert legacy_exporters._safe_output_stem is exporters._safe_output_stem


def test_public_all_lists_exclude_private_names():
    for module in (color_spaces, extractors, legacy_clustering, legacy_exporters):
        assert all(not name.startswith("_") for name in module.__all__)


def test_package_exports_batch_result():
    assert color_analysis_tool.BatchOutcome is BatchOutcome
    assert color_analysis_tool.BatchResult is BatchResult
    assert color_analysis_tool.OutputChecksum is OutputChecksum


def test_package_exports_provenance_records():
    assert color_analysis_tool.ProfileRecord is ProfileRecord
    assert color_analysis_tool.TruncationRecord is TruncationRecord
    assert color_analysis_tool.RunConfiguration is RunConfiguration


def test_package_exports_image_limit_error():
    assert color_analysis_tool.ImageLimitError is AnalyzerImageLimitError
    assert issubclass(color_analysis_tool.ImageLimitError, OSError)
    assert "ImageLimitError" in color_analysis_tool.__all__


def test_source_version_reads_pyproject(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.2.3"\n', encoding="utf-8")
    monkeypatch.setattr(
        version_module,
        "__file__",
        str(tmp_path / "src/color_analysis_tool/_version.py"),
    )
    assert version_module._source_version() == "1.2.3"


def test_version_falls_back_to_source_checkout(monkeypatch):
    monkeypatch.setattr(
        version_module,
        "_distribution_version",
        _missing_distribution,
    )
    monkeypatch.setattr(version_module, "_source_version", lambda: "1.2.3")
    assert version_module._get_version() == "1.2.3"


def test_version_returns_unknown_without_metadata_or_pyproject(monkeypatch):
    monkeypatch.setattr(
        version_module,
        "_distribution_version",
        _missing_distribution,
    )
    monkeypatch.setattr(
        version_module,
        "_source_version",
        _missing_source,
    )
    assert version_module._get_version() == "unknown"
