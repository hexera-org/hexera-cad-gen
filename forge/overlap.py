"""Independent positive-volume overlap screen for small first-order tetrahedral meshes."""

from itertools import combinations

import numpy as np
from scipy.spatial import cKDTree

EDGES = np.array(list(combinations(range(4), 2)))
FACES = np.array(list(combinations(range(4), 3)))
LIMIT = 3_000_000


def _axes(a, b):
    # Separating directions for two convex polyhedra: both face-normal sets
    # and pairwise edge cross products. Work in a translated local frame.
    for vertices in (a, b):
        i, j, k = FACES.T
        yield np.cross(vertices[:, j] - vertices[:, i], vertices[:, k] - vertices[:, i])
    i, j = EDGES.T
    av = a[:, j] - a[:, i]
    bv = b[:, j] - b[:, i]
    yield np.cross(av[:, :, None, :], bv[:, None, :, :]).reshape(len(a), 36, 3)


def overlaps(a, b, tol):
    a, b = a - a[:, :1], b - a[:, :1]
    result = np.ones(len(a), dtype=bool)
    for axes in _axes(a, b):
        scale = np.linalg.norm(axes, axis=2)
        pa = axes @ a.transpose(0, 2, 1)
        pb = axes @ b.transpose(0, 2, 1)
        span = np.minimum(pa.max(2), pb.max(2)) - np.maximum(pa.min(2), pb.min(2))
        separated = ((span <= tol * scale) & (scale > 0)).any(axis=1)
        result &= ~separated
        if not result.any():
            break
    return result


def check_overlap(points, cells, limit=LIMIT):
    """Pair each larger bounding cube with all smaller possible intersections."""
    tets = points[cells]
    lo, hi = tets.min(1), tets.max(1)
    centers = (lo + hi) / 2
    radius = (hi - lo).max(1) / 2
    tree = cKDTree(centers)
    tol = max(1e-10, float(np.ptp(points, axis=0).max()) * 1e-11)
    tested = 0
    # A fixed query batch keeps a large tetrahedron from forcing an N² array.
    width = max(1, min(256, 500000 // len(cells)))
    for start in range(0, len(cells), width):
        indices = np.arange(start, min(start + width, len(cells)))
        neighbors = tree.query_ball_point(
            centers[indices], 2 * radius[indices] + tol, p=np.inf
        )
        i = np.repeat(indices, [len(x) for x in neighbors])
        j = np.concatenate(neighbors)
        keep = (radius[i] > radius[j]) | ((radius[i] == radius[j]) & (i < j))
        i, j = i[keep], j[keep]
        keep = np.all((hi[i] > lo[j] + tol) & (hi[j] > lo[i] + tol), axis=1)
        i, j = i[keep], j[keep]
        # Face neighbors already passed the opposite-winding and positive-volume checks.
        common = (cells[i, :, None] == cells[j, None, :]).sum(axis=(1, 2))
        i, j = i[common < 3], j[common < 3]
        tested += len(i)
        if tested > limit:
            raise ValueError("overlap pair budget exceeded; unverified")
        for offset in range(0, len(i), 2048):
            left, right = i[offset : offset + 2048], j[offset : offset + 2048]
            hit = np.flatnonzero(overlaps(tets[left], tets[right], tol))
            if len(hit):
                raise ValueError(
                    f"overlapping tetrahedra {left[hit[0]]} and {right[hit[0]]}"
                )
    return {"pairs": tested, "tolerance_mm": tol, "method": "tet-sat-v1"}
