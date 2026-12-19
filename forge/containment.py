"""Reverse fixture check for a closed, oriented, non-overlapping linear mesh.

A connected open gauge not intersecting the skin is entirely on one side.
Classify an interior point against the tetrahedra as well as checking the skin.
Unsupported difference geometry is never cleared by absence of samples.
"""

import math

import numpy as np

from .local import (
    EPS_MM,
    bore_axis,
    clipped_groups,
    closest_to_axis,
    margin,
    mesh_fixtures,
)

METHOD = "connected-gauge-v1"


def contains(tets, point):
    candidates = tets[
        ((tets.min(1) <= point + EPS_MM) & (tets.max(1) >= point - EPS_MM)).all(1)
    ]
    if not len(candidates):
        return False
    edges = candidates[:, 1:] - candidates[:, :1]
    weights = np.linalg.solve(
        edges.transpose(0, 2, 1), (point - candidates[:, 0])[..., None]
    )[..., 0]
    if not np.isfinite(weights).all():
        raise ValueError("ill-conditioned point classification")
    return bool(((weights.min(1) >= -1e-10) & (weights.sum(1) <= 1 + 1e-10)).any())


def box_frame(shape):
    kind, x, y, z, w, h, d, *angle = shape
    half = np.array([w, h, d]) * 0.5
    if kind == "box":
        return np.array([x, y, z]) + half, np.eye(3), half
    theta = math.radians(angle[0])
    c, s = math.cos(theta), math.sin(theta)
    return (
        np.array([x, y, z + d / 2]),
        np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]]),
        half,
    )


def clip(poly, axis, sign, bound):
    """Clip a convex polygon to sign*x <= bound, including crossing edges."""
    result = []
    prev = poly[-1]
    for v in poly:
        a = sign * prev[axis] - bound
        b = sign * v[axis] - bound
        if (a > 0) != (b > 0):
            result.append(prev + (v - prev) * (a / (a - b)))
        if b <= 0:
            result.append(v)
        prev = v
    return np.asarray(result)


def box_check(triangles, shape, holes):
    center, axes, half = box_frame(shape)
    seed = center
    if holes:
        # A single vertical prism strictly interior in XY leaves the open
        # box connected, even if the removal extends through either end.
        if len(holes) != 1 or holes[0][0] not in ("box", "rotbox", "z"):
            return None, None
        hole = holes[0]
        if hole[0] == "z":
            extent = np.abs((np.array(hole[1:4]) - center) @ axes)[:2] + hole[-1]
        else:
            origin, rotation, size = box_frame(hole)
            extent = (
                np.abs((origin - center) @ axes) + size @ np.abs(rotation.T @ axes)
            )[:2]
        if np.any(extent >= half[:2] - 4 * EPS_MM):
            return None, None
        seed = center + axes[:, 0] * ((extent[0] + half[0]) / 2)
    local = (triangles - center) @ axes
    inside = half - EPS_MM
    candidates = np.flatnonzero(
        ((local.max(1) > -inside) & (local.min(1) < inside)).all(1)
    )
    if len(candidates) > 20000:
        return None, None
    for index in candidates:
        poly = local[index]
        for axis in range(3):
            for sign in (-1, 1):
                poly = clip(poly, axis, sign, inside[axis])
                if not len(poly):
                    break
            if not len(poly):
                break
        if not len(poly):
            continue
        # A convex exclusion contains the complete clipped polygon iff
        # it contains every vertex. Contact within EPS_MM is numerical.
        if holes and np.all(margin(poly @ axes.T + center, holes[0]) >= -EPS_MM):
            continue
        return seed, int(index)
    return seed, None


def round_check(triangles, shape):
    axis = "xyz".index(shape[0][-1])
    inner = shape[-2] if shape[0].startswith("ring_") else 0
    outer = shape[-1]
    if outer - inner <= 4 * EPS_MM:
        return None, None
    origin = np.array(shape[1:4], dtype=float)
    seed = origin.copy()
    seed[axis] += shape[4] / 2
    seed[(axis + 1) % 3] += (inner + outer) / 2
    lo = origin[axis] + EPS_MM
    hi = origin[axis] + shape[4] - EPS_MM
    for indices, poly in clipped_groups(triangles, axis, lo, hi):
        if inner:
            # Radius on each connected polygon spans [min,max]. The max
            # occurs at a vertex. Only polygons reaching the annulus matter.
            radial = np.linalg.norm(np.delete(poly - origin, axis, axis=2), axis=2)
            keep = radial.max(1) > inner + EPS_MM
            indices, poly = indices[keep], poly[keep]
        if len(poly):
            radius, pos, _ = closest_to_axis(poly, axis, origin)
            if radius < outer - EPS_MM:
                return seed, int(indices[pos])
    return seed, None


def check(points, cells, surface, spec, values):
    _, probes = mesh_fixtures(spec, values)
    tets, skin = points[cells], points[surface]
    results = {}
    for name, probe in probes.items():
        want, shape, holes = probe
        if bore_axis(probe) is not None:
            # Local screen separately projects every intersecting tetrahedron.
            results[name] = {"status": "projected"}
            continue
        if shape[0] in ("box", "rotbox"):
            seed, triangle = box_check(skin, shape, holes)
        elif not holes and shape[0] in ("x", "y", "z", "ring_x", "ring_y", "ring_z"):
            seed, triangle = round_check(skin, shape)
        else:
            seed = None
        if seed is None:
            results[name] = {"status": "unverified"}
            continue
        present = contains(tets, seed)
        results[name] = {
            "status": "pass"
            if triangle is None and present == (want == "material")
            else "review",
            "seed_mm": seed.tolist(),
            "in_mesh": present,
            "boundary_triangle": triangle,
        }
    states = {v["status"] for v in results.values()}
    status = (
        "review"
        if "review" in states
        else "unverified"
        if "unverified" in states
        else "pass"
    )
    return {"method": METHOD, "status": status, "regions": results}
