"""Import contracts for the organized modules and their compatibility shims."""

import color_analysis_tool
from color_analysis_tool import clustering as legacy_clustering
from color_analysis_tool import color_spaces
from color_analysis_tool import exporters as legacy_exporters
from color_analysis_tool.analyzer import BatchResult
from color_analysis_tool.analyzer import ColorConverter as AnalyzerColorConverter
from color_analysis_tool.analyzer import ColorHarmony as AnalyzerColorHarmony
from color_analysis_tool.analyzer import RunConfiguration
from color_analysis_tool.color_spaces import cam16, core, distance
from color_analysis_tool.color_spaces.converter import ColorConverter
from color_analysis_tool.extractors import clustering
from color_analysis_tool.harmonics import ColorHarmony
from color_analysis_tool.io import exporters
from color_analysis_tool.provenance import ProfileRecord, TruncationRecord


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


def test_io_and_legacy_exporters_share_implementation():
    assert legacy_exporters.save_analysis is exporters.save_analysis
    assert legacy_exporters._safe_output_stem is exporters._safe_output_stem


def test_package_exports_batch_result():
    assert color_analysis_tool.BatchResult is BatchResult


def test_package_exports_provenance_records():
    assert color_analysis_tool.ProfileRecord is ProfileRecord
    assert color_analysis_tool.TruncationRecord is TruncationRecord
    assert color_analysis_tool.RunConfiguration is RunConfiguration
