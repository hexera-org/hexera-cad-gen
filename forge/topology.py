"""Development-only action/face diagnostic. Never infer a pass from features."""

import math
from collections import Counter
from itertools import combinations

import numpy as np

from .local import margin


def adjacency(graph):
    """Validate the face multigraph, including two uses of a seam on one face."""
    faces = graph["faces"]
    n = len(faces)
    if not 1 <= n <= 256:
        raise ValueError("invalid face population")

    def endpoints(edge):
        a, b = edge["faces"]
        if any(type(i) is not int or not 0 <= i < n for i in (a, b)):
            raise ValueError("invalid face index")
        return min(a, b), max(a, b)

    counts = Counter()
    adjacent = set()
    for edge in graph["incidence"]:
        pair = endpoints(edge)
        counts.update(pair)
        adjacent.add(pair)
        if not 0 < edge["length_mm"] < math.inf:
            raise ValueError("invalid curve length")
    if not counts or any(
        counts[i] != face["edge_uses"] for i, face in enumerate(faces)
    ):
        raise ValueError("edge use mismatch")
    missing = set(combinations(range(n), 2)) - adjacent
    for edge in graph["proximity"]:
        pair = endpoints(edge)
        if pair not in missing or not 0 <= edge["distance_mm"] < math.inf:
            raise ValueError("duplicate or conflicting proximity pair")
        missing.remove(pair)
    if missing:
        raise ValueError("incomplete proximity coverage")


def signature(x):
    """Pool endpoint interactions weighted by old/new tool proximity.

    Face centres are descriptors, not guaranteed points on trimmed surfaces.
    No child geometry, family, case names, target or grader verdicts are used.
    """
    graph = x["graph"]
    adjacency(graph)
    h = x["mesher"]["size_mm"]
    faces = graph["faces"]
    points = np.array([f["centroid_mm"] for f in faces], dtype=float)
    areas = np.array([f["area_mm2"] for f in faces], dtype=float)
    if not (
        0 < h < math.inf
        and np.isfinite(points).all()
        and np.isfinite(areas).all()
        and np.all(areas > 0)
    ):
        raise ValueError("invalid face geometry")
    old = []
    new = []
    for edit in x["edits"]:
        i = edit["index"]
        if type(i) is not int or not 0 <= i < len(x["program"]):
            raise ValueError("invalid action index")
        old.append(x["program"][i]["shape"])
        if edit["replace"] is not None:
            new.append(edit["replace"]["shape"])

    def signal(tools):
        if not tools:
            return np.zeros(len(faces))
        return np.maximum.reduce(
            [1 / (1 + np.abs(margin(points, t)) / h) for t in tools]
        )

    before, after = signal(old), signal(new)
    area = np.sqrt(areas) / h
    descriptors = [area, before, after, after - before]
    features = []
    for layer, metric in [("incidence", "length_mm"), ("proximity", "distance_mm")]:
        edges = graph[layer]
        for signal_at in descriptors:
            products = []
            differences = []
            for edge in edges:
                i, j = edge["faces"]
                weight = 1 / (1 + edge[metric] / h)
                products.append(weight * signal_at[i] * signal_at[j])
                differences.append(weight * (signal_at[i] - signal_at[j]) ** 2)
            features.extend([math.fsum(products), math.fsum(differences)])
    if not np.isfinite(features).all():
        raise ValueError("nonfinite action signature")
    return tuple(round(v, 10) for v in features)
