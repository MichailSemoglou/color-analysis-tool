"""Backward-compatible imports for the perceptual clustering engine."""

from .extractors.clustering import (
    CONVERGENCE_TOLERANCE,
    KMEANS_SEED,
    MAX_ITERATIONS,
    MERGE_DELTA_E,
    SAMPLE_CAP,
    Cluster,
    _assign_all,
    _centroid_to_rgb,
    _fit_kmeans,
    _init_kmeans_plus_plus,
    _merge_near_duplicates,
    _squared_distance,
    _subsample,
    extract_palette,
)

__all__ = [
    "CONVERGENCE_TOLERANCE",
    "KMEANS_SEED",
    "MAX_ITERATIONS",
    "MERGE_DELTA_E",
    "SAMPLE_CAP",
    "Cluster",
    "_assign_all",
    "_centroid_to_rgb",
    "_fit_kmeans",
    "_init_kmeans_plus_plus",
    "_merge_near_duplicates",
    "_squared_distance",
    "_subsample",
    "extract_palette",
]
