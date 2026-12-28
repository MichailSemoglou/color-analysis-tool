"""Perceptual palette extraction: deterministic k-means++ in OKLab.

This is the v2 palette engine. Unique visible colors (weighted by pixel
count) are clustered with k-means++ in OKLab, the approximately uniform
perceptual space of Ottosson (2020). Three properties make the output
suitable for reproducible research:

- Deterministic: a fixed seed drives both the subsampling of high-color
  images and the k-means++ initialization, so repeated runs on the same
  image produce byte-identical palettes.
- Coverage-weighted: cluster weights are the exact share of visible
  pixels assigned to each cluster, computed over every unique color,
  not over the subsample used for fitting.
- Perceptually deduplicated: clusters closer than MERGE_DELTA_E in
  the selected distance metric (CIEDE2000 by default, or CAM16-UCS)
  are merged, per the just-noticeable-difference literature (Mahy et
  al. 1994; CIE 142-2001).

Reference:
- Arthur, D., & Vassilvitskii, S. (2007). k-means++: The advantages of
  careful seeding. In *Proceedings of the Eighteenth Annual ACM-SIAM
  Symposium on Discrete Algorithms (SODA '07)* (pp. 1027-1035). Society
  for Industrial and Applied Mathematics.
- Efraimidis, P. S., & Spirakis, P. G. (2006). Weighted random sampling
  with a reservoir. *Information Processing Letters, 97*(5), 181-185.
  https://doi.org/10.1016/j.ipl.2005.11.003
"""

import logging
import random
from dataclasses import dataclass

from ..color_spaces.core import (
    RGB,
    OKLab,
    _validate_rgb,
    gamut_map_oklch,
    oklab_to_oklch,
    rgb_to_oklab,
)
from ..color_spaces.distance import DEFAULT_DISTANCE, get_distance_metric

logger = logging.getLogger(__name__)

# Fixed seed for reproducible subsampling and k-means++ initialization
KMEANS_SEED = 0

# Upper bound on requested clusters; matches the CLI max_colors ceiling
# so direct callers face the same palette-size ceiling as analysis runs
MAX_K = 256

# Working-set cap: images with more unique visible colors are reduced to
# a weighted subsample before fitting (Efraimidis and Spirakis 2006)
SAMPLE_CAP = 4096

# k-means iteration bound; convergence usually stops earlier
MAX_ITERATIONS = 20

# Centroid movement below which iteration stops
CONVERGENCE_TOLERANCE = 1e-6

# Near-duplicate merge threshold in the active distance metric's units,
# roughly one just-noticeable difference for uniform patches in
# CIEDE2000 (Mahy et al. 1994)
MERGE_DELTA_E = 2.2


@dataclass
class Cluster:
    """One palette entry produced by the perceptual engine.

    Attributes:
        rgb: Representative color of the cluster (centroid gamut-mapped to
            sRGB in OkLCh)
        weight: Percentage of visible pixels covered by the cluster (0-100)
    """

    rgb: RGB
    weight: float


def _subsample(items: list[tuple[RGB, int]], cap: int, rng: random.Random) -> list[tuple[RGB, int]]:
    """Weighted subsample without replacement via Efraimidis-Spirakis keys.

    The key u ** (1 / w) per item is the reservoir method of Efraimidis
    and Spirakis (2006): each unique color draws from the seeded RNG, so
    frequent colors are likely to survive while rare colors still can.
    Deterministic for a fixed seed and input order.
    """
    if len(items) <= cap:
        return items
    keyed = sorted(
        items,
        key=lambda item: rng.random() ** (1.0 / item[1]) if item[1] > 0 else 0.0,
        reverse=True,
    )
    return keyed[:cap]


def _squared_distance(a: OKLab, b: OKLab) -> float:
    """Squared Euclidean distance in OKLab."""
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2


def _init_kmeans_plus_plus(
    points: list[OKLab], weights: list[int], k: int, rng: random.Random
) -> list[OKLab]:
    """k-means++ seeding: first center weighted by count, the rest by D^2."""
    first = rng.choices(range(len(points)), weights=weights, k=1)[0]
    centroids = [points[first]]
    while len(centroids) < k:
        d2 = [w * min(_squared_distance(p, c) for c in centroids) for p, w in zip(points, weights)]
        if sum(d2) == 0:
            # Fewer distinct points than k; pad with the first point
            centroids.append(points[0])
        else:
            centroids.append(points[rng.choices(range(len(points)), weights=d2, k=1)[0]])
    return centroids


def _fit_kmeans(points: list[OKLab], weights: list[int], k: int, rng: random.Random) -> list[OKLab]:
    """Weighted k-means over OKLab points with a fixed iteration bound."""
    centroids = _init_kmeans_plus_plus(points, weights, k, rng)
    for _iteration in range(MAX_ITERATIONS):
        sums = [[0.0, 0.0, 0.0] for _ in range(k)]
        counts = [0] * k
        for point, weight in zip(points, weights):
            nearest = min(range(k), key=lambda c: _squared_distance(point, centroids[c]))
            sums[nearest][0] += point[0] * weight
            sums[nearest][1] += point[1] * weight
            sums[nearest][2] += point[2] * weight
            counts[nearest] += weight

        movement = 0.0
        new_centroids: list[OKLab] = []
        for idx in range(k):
            if counts[idx] == 0:
                # Empty cluster: reseed at the point farthest from its
                # nearest centroid (deterministic tie-break by index)
                farthest = max(
                    range(len(points)),
                    key=lambda i: (
                        min(_squared_distance(points[i], c) for c in centroids),
                        -i,
                    ),
                )
                new_centroids.append(points[farthest])
            else:
                new_centroids.append(
                    (
                        sums[idx][0] / counts[idx],
                        sums[idx][1] / counts[idx],
                        sums[idx][2] / counts[idx],
                    )
                )
            movement += _squared_distance(new_centroids[idx], centroids[idx])
        centroids = new_centroids
        if movement < CONVERGENCE_TOLERANCE:
            break
    return centroids


def _assign_all(
    items: list[tuple[RGB, int]], centroids: list[OKLab]
) -> tuple[list[OKLab], list[int]]:
    """Assign every unique color to its nearest centroid.

    Returns per-cluster pixel counts computed over the full input (not
    the fitting subsample) and centroids recomputed as weighted OKLab
    means of their assigned colors. Clusters left empty are dropped.
    Statistics accumulate in place, so memory stays bounded by the
    cluster count, not the unique-color count.
    """
    k = len(centroids)
    counts = [0] * k
    sums = [[0.0, 0.0, 0.0] for _ in range(k)]
    for rgb, count in items:
        point = rgb_to_oklab(rgb)
        nearest = min(range(k), key=lambda c: _squared_distance(point, centroids[c]))
        counts[nearest] += count
        sums[nearest][0] += point[0] * count
        sums[nearest][1] += point[1] * count
        sums[nearest][2] += point[2] * count

    new_centroids: list[OKLab] = []
    new_counts: list[int] = []
    for idx in range(k):
        if counts[idx] == 0:
            continue
        total = counts[idx]
        new_centroids.append(
            (
                sums[idx][0] / total,
                sums[idx][1] / total,
                sums[idx][2] / total,
            )
        )
        new_counts.append(total)
    return new_centroids, new_counts


def _merge_near_duplicates(
    centroids: list[OKLab], counts: list[int], distance: str = DEFAULT_DISTANCE
) -> tuple[list[OKLab], list[int]]:
    """Greedily merge clusters closer than MERGE_DELTA_E in a metric.

    The heavier cluster absorbs the lighter one; the merged centroid is
    the count-weighted mean in OKLab. Repeats until no pair is below the
    threshold.

    Args:
        centroids: Cluster centroids in OKLab.
        counts: Pixel counts matching centroids.
        distance: Distance metric identifier, "ciede2000" or "cam16_ucs".
    """
    metric = get_distance_metric(distance)
    centroids = list(centroids)
    counts = list(counts)
    while True:
        coordinates = [metric.from_oklab(c) for c in centroids]
        merged = False
        for i in range(len(centroids)):
            for j in range(i + 1, len(centroids)):
                if metric.delta(coordinates[i], coordinates[j]) < MERGE_DELTA_E:
                    keep, drop = (i, j) if counts[i] >= counts[j] else (j, i)
                    total = counts[keep] + counts[drop]
                    centroids[keep] = tuple(
                        (centroids[keep][ch] * counts[keep] + centroids[drop][ch] * counts[drop])
                        / total
                        for ch in range(3)
                    )  # type: ignore[assignment]
                    counts[keep] = total
                    del centroids[drop], counts[drop]
                    merged = True
                    break
            if merged:
                break
        if not merged:
            return centroids, counts


def _centroid_to_rgb(centroid: OKLab) -> RGB:
    """Map a cluster centroid to sRGB through OkLCh chroma reduction.

    A centroid averaged from in-gamut colors can still fall outside the
    sRGB gamut; clipping it with oklab_to_rgb would shift its hue. Route
    through OkLCh and reduce chroma instead, per the CSS Color 4
    gamut-mapping approach used for harmony colors.
    """
    return gamut_map_oklch(oklab_to_oklch(centroid))


def extract_palette(
    counts: dict[RGB, int],
    k: int,
    seed: int = KMEANS_SEED,
    distance: str = DEFAULT_DISTANCE,
) -> list[Cluster]:
    """Cluster unique visible colors into a perceptual palette.

    Args:
        counts: Mapping of RGB color to visible-pixel count, as produced
            by _count_visible_rgb (transparent pixels already excluded)
        k: Maximum number of clusters; merging may yield fewer
        seed: Seed for the subsample draw and k-means++ initialization
        distance: Distance metric for merging near-duplicate clusters,
            "ciede2000" (default) or "cam16_ucs"

    Returns:
        Clusters sorted by weight descending, heaviest first. Weights are
        percentages of the total visible-pixel count and sum to 100 (up
        to rounding). An empty counts mapping or one with no positive
        counts yields an empty list; zero-count entries are ignored.

    Raises:
        ValueError: If k is not an integer between 1 and MAX_K, if any
            RGB key does not hold three channel values in 0-255, if any
            count is not a non-negative integer, or if distance is not a
            supported metric.
    """
    if isinstance(k, bool) or not isinstance(k, int) or k < 1:
        raise ValueError(f"k must be at least 1, got {k!r}")
    if k > MAX_K:
        raise ValueError(f"k must be at most {MAX_K}, got {k!r}")
    get_distance_metric(distance)

    for rgb, count in counts.items():
        _validate_rgb(rgb, "extract_palette")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError(
                f"pixel counts must be non-negative integers, got {count!r} for {rgb!r}"
            )
    items = sorted((rgb, count) for rgb, count in counts.items() if count > 0)
    total = sum(count for _, count in items)
    if total == 0:
        return []

    if len(items) <= k:
        # Fewer unique colors than requested clusters: exact palette
        clusters = [Cluster(rgb=rgb, weight=round(100 * count / total, 2)) for rgb, count in items]
        clusters.sort(key=lambda c: (-c.weight, c.rgb))
        return clusters

    rng = random.Random(seed)
    working = _subsample(items, SAMPLE_CAP, rng)
    points = [rgb_to_oklab(rgb) for rgb, _ in working]
    weights = [count for _, count in working]

    logger.info(
        f"Fitting k-means++ (k={k}) on {len(working)} weighted colors ({len(items)} unique)"
    )
    centroids = _fit_kmeans(points, weights, k, rng)

    # Exact coverage: assign every unique color to its nearest centroid
    # and recompute centroids over the full assignment
    centroids, exact_counts = _assign_all(items, centroids)

    centroids, exact_counts = _merge_near_duplicates(centroids, exact_counts, distance)

    clusters = [
        Cluster(rgb=_centroid_to_rgb(centroid), weight=round(100 * count / total, 2))
        for centroid, count in zip(centroids, exact_counts)
    ]
    clusters.sort(key=lambda c: (-c.weight, c.rgb))
    return clusters
