"""Import contracts for the organized modules and their compatibility shims."""

from color_analysis_tool import clustering as legacy_clustering
from color_analysis_tool import color_spaces
from color_analysis_tool import exporters as legacy_exporters
from color_analysis_tool.analyzer import ColorConverter as AnalyzerColorConverter
from color_analysis_tool.analyzer import ColorHarmony as AnalyzerColorHarmony
from color_analysis_tool.color_spaces import core
from color_analysis_tool.color_spaces.converter import ColorConverter
from color_analysis_tool.extractors import clustering
from color_analysis_tool.harmonics import ColorHarmony
from color_analysis_tool.io import exporters


def test_color_spaces_package_preserves_core_exports():
    assert color_spaces.rgb_to_oklab is core.rgb_to_oklab
    assert color_spaces.gamut_map_oklch is core.gamut_map_oklch


def test_converter_and_harmony_paths_share_implementations():
    assert AnalyzerColorConverter is ColorConverter
    assert AnalyzerColorHarmony is ColorHarmony


def test_extractors_and_legacy_clustering_share_implementation():
    assert legacy_clustering.extract_palette is clustering.extract_palette
    assert legacy_clustering._fit_kmeans is clustering._fit_kmeans


def test_io_and_legacy_exporters_share_implementation():
    assert legacy_exporters.save_analysis is exporters.save_analysis
    assert legacy_exporters._safe_output_stem is exporters._safe_output_stem
