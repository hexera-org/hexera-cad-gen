"""STEP metrology for the axial carrier family, independent of feature IDs."""

import math

import gmsh
import numpy as np

from .inspect import import_step
from .program import volume


def rims(path):
    facts = import_step(path)
    if facts["solids"] != 1:
        raise ValueError("expected one component")
    m = gmsh.model
    result = []
    for entity in m.getEntities(1):
        if m.getType(*entity) != "Circle" or m.getBoundary([entity]):
            continue
        x, y, z = m.occ.getCenterOfMass(*entity)
        bounds = m.getBoundingBox(*entity)
        if bounds[5] - bounds[2] < 1e-5:
            result.append(
                [round(v, 7) for v in (x, y, z, m.occ.getMass(*entity) / math.tau)]
            )
    return sorted(result)


def overlap(a, b):
    gmsh.clear()
    occ = gmsh.model.occ
    first, second = (occ.importShapes(str(path)) for path in (a, b))
    common, _ = occ.intersect(first, second)
    value = volume(common)
    if not math.isfinite(value) or value < 0:
        raise ValueError("invalid intersection")
    return value


def pattern(edges, z, radius):
    centers = sorted([x, y] for x, y, height, r in edges if height == z and r == radius)
    if len(centers) != 4 or len(set(map(tuple, centers))) != 4:
        raise ValueError("ambiguous hole pattern")
    return centers


def axis(edges, z):
    return sorted(r for x, y, height, r in edges if height == z and x == y == 0)


def bearing_intrusion(radius, seat):
    """Annulus less the offset +Y feed. Pilots lie outside both radii."""
    if radius <= seat:
        return 0.0
    # At x=8+1.5 sin(t) the port spans 3 cos(t) along z. Integrate
    # its chord through the positive-y side of the interfering annulus.
    nodes, weights = np.polynomial.legendre.leggauss(32)
    theta = nodes * math.pi / 2
    x = 8 + 1.5 * np.sin(theta)
    chord = np.sqrt(radius**2 - x**2) - np.sqrt(seat**2 - x**2)
    removed = math.pi / 2 * (weights @ (4.5 * np.cos(theta) ** 2 * chord))
    return float(12 * math.pi * (radius**2 - seat**2) - removed)


def evaluate(state, features, intersections, requirements):
    body, lid, ring, shaft = (
        features[k] for k in ("housing", "cover", "bearing", "shaft")
    )
    opening, seat = axis(body, 14)
    bore, radius = axis(ring, 14)
    (journal,) = axis(shaft, -6)
    (bottom,) = axis(body, 0)
    top, boss = axis(body, 26)
    pilots = pattern(body, 26, 1.6)
    holes = pattern(lid, 26, 2.1)
    mounts = pattern(body, 0, 3)
    if not (
        pattern(body, 16, 1.6) == pilots
        and pattern(lid, 29, 2.1)
        == pattern(lid, 29, 3.5)
        == pattern(lid, 32, 3.5)
        == holes
        and pattern(body, 4, 3) == pattern(body, 4, 5) == pattern(body, 8, 5) == mounts
        and opening == bottom == 10
        and seat == top
        and axis(ring, 26) == [bore, radius]
        and axis(shaft, 38) == [journal]
    ):
        raise ValueError("inconsistent end rims")
    (pitch,) = {math.hypot(*xy) for xy in pilots}
    web = pitch - seat - 1.6
    mismatch = max(math.dist(a, b) for a, b in zip(pilots, holes, strict=True))
    expected = bearing_intrusion(radius, seat)
    shared = intersections["bearing_housing"]
    if not math.isclose(shared, expected, rel_tol=1e-5, abs_tol=1e-6):
        raise ValueError("bearing intrusion disagreement")
    checks = {
        "bearing_od": radius * 2 == state["od_mm"],
        "seat_fit": math.isclose(
            seat - radius, requirements["seat_gap_mm"], abs_tol=1e-7
        ),
        "shaft_fit": math.isclose(
            bore - journal, requirements["journal_gap_mm"], abs_tol=1e-7
        ),
        "pilot_web": web >= requirements["min_web_mm"],
        "cover_alignment": mismatch <= 1e-7,
        "cover_register": axis(lid, 26) == axis(lid, 32) == [10, boss],
        "mounts": mounts == requirements["mount_xy_mm"],
        "no_overlap": max(intersections.values()) <= 1e-6,
    }
    return {
        "checks": checks,
        "accepted": all(checks.values()),
        "seat_gap_mm": seat - radius,
        "integrated_intrusion_mm3": expected,
        "pilot_web_mm": web,
        "cover_offset_mm": mismatch,
        "overlap_mm3": intersections,
    }
