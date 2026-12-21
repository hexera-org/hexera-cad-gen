"""Sandbox-only program checks. A screen is not manufacturing qualification."""

from itertools import combinations, product
from math import isfinite

import gmsh

from ..program import build, volume

MIN_WEB_MM = 0.5


def _samples(ab, bb, i):
    lo, hi = max(ab[i], bb[i]), min(ab[i + 3], bb[i + 3])
    if hi - lo <= 1e-6:
        return ()
    return tuple(lo + (hi - lo) * t for t in (0.5, 0.25, 0.75))


def _interval(a, b, body, axis, x, y, s, t):
    model = gmsh.model

    def point(f):
        xyz = [s, t]
        xyz.insert(axis, x + f * (y - x))
        return xyz

    if not model.isInside(*a, point(0)) or not model.isInside(*b, point(1)):
        return None
    if all(model.isInside(*body, point(f)) for f in (0.1, 0.5, 0.9)) and not any(
        model.isInside(*body, point(f)) for f in (-0.05, 1.05)
    ):
        return {
            "status": "fail",
            "minimum_mm": MIN_WEB_MM,
            "measured_mm": abs(y - x),
            "from_mm": point(0),
            "to_mm": point(1),
        }
    return None


def thin_web():
    """Look for a thin solid interval, not just a pair of nearby surfaces."""
    model = gmsh.model
    (body,) = model.getEntities(3)
    groups = [[], [], []]
    for face in model.getEntities(2):
        if model.getType(*face) != "Plane":
            continue
        box = model.getBoundingBox(*face)
        for axis in range(3):
            if box[axis + 3] - box[axis] <= 1e-6:
                groups[axis].append((face, box, model.occ.getCenterOfMass(*face)[axis]))
    for axis, group in enumerate(groups):
        u, v = [i for i in range(3) if i != axis]
        for (a, ab, x), (b, bb, y) in combinations(group, 2):
            width = abs(y - x)
            if not 1e-6 < width < MIN_WEB_MM - 1e-6:
                continue

            for s, t in product(_samples(ab, bb, u), _samples(ab, bb, v)):
                if fault := _interval(a, b, body, axis, x, y, s, t):
                    return fault
    return None


def reference_overlap(steps):
    """Compare an imported candidate with a trusted reference in the brief frame."""
    model = gmsh.model
    (candidate,) = model.getEntities(3)
    actual = volume([candidate])
    build(steps, [])
    (reference,) = [body for body in model.getEntities(3) if body != candidate]
    expected = volume([reference])
    common, _ = model.occ.intersect([candidate], [reference])
    shared = volume([body for body in common if body[0] == 3])
    if (
        not all(isfinite(v) and v > 0 for v in (expected, actual, shared))
        or shared > min(actual, expected) + 1e-6
    ):
        raise ValueError("invalid reference intersection")
    shared = min(shared, actual, expected)
    union = actual + expected - shared
    return {
        "iou": shared / union,
        "added_mm3": actual - shared,
        "removed_mm3": expected - shared,
    }
