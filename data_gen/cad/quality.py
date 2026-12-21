"""Sandbox-only program checks. A screen is not manufacturing qualification."""

from math import isfinite

import gmsh

from ..program import build, volume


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
