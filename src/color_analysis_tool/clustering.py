"""Deprecated compatibility imports for the perceptual clustering engine.

This module remains available during the 4.x series and is scheduled for
removal in 5.0. Import clustering APIs from color_analysis_tool.extractors.
"""

from .extractors.clustering import (
    CONVERGENCE_TOLERANCE,
    KMEANS_SEED,
    MAX_ITERATIONS,
    MAX_K,
    MERGE_DELTA_E,
    SAMPLE_CAP,
    Cluster,
    extract_palette,
)
from .extractors.clustering import (
    _assign_all as _assign_all,
)
from .extractors.clustering import (
    _centroid_to_rgb as _centroid_to_rgb,
)
from .extractors.clustering import (
    _fit_kmeans as _fit_kmeans,
)
from .extractors.clustering import (
    _init_kmeans_plus_plus as _init_kmeans_plus_plus,
)
from .extractors.clustering import (
    _merge_near_duplicates as _merge_near_duplicates,
)
from .extractors.clustering import (
    _squared_distance as _squared_distance,
)
from .extractors.clustering import (
    _subsample as _subsample,
)

__all__ = [
    "CONVERGENCE_TOLERANCE",
    "KMEANS_SEED",
    "MAX_ITERATIONS",
    "MAX_K",
    "MERGE_DELTA_E",
    "SAMPLE_CAP",
    "Cluster",
    "extract_palette",
]
