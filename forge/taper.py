"""STEP datum for one expanding conical bore through vertical round stock."""

import math

import gmsh

from .datum import DISTANCE_MM
from .program import number


def validate(want, bounds):
    if not isinstance(want, dict) or set(want) != {"center_mm"}:
        raise ValueError("invalid coaxial taper")
    center = want["center_mm"]
    if not isinstance(center, list) or len(center) != 2:
        raise ValueError("expected taper XY center")
    radii = [abs(number(center[i % 3]) - bounds[i]) for i in (0, 1, 3, 4)]
    if (
        not all(bounds[i] < v < bounds[i + 3] for i, v in enumerate(center))
        or max(radii) - min(radii) > DISTANCE_MM
    ):
        raise ValueError("taper stock must be round and centered")


def measure(bounds):
    """Require two annular end planes sharing the same cone and cylinder."""
    m = gmsh.model
    faces = {tag: m.getType(dim, tag) for dim, tag in m.getEntities(2)}
    if sorted(faces.values()) != ["Cone", "Cylinder", "Plane", "Plane"]:
        raise ValueError("expected one conical through bore in cylindrical stock")
    ends = {}
    for plane, kind in faces.items():
        if kind != "Plane":
            continue
        loops = m.occ.getCurveLoops(plane)[1]
        if len(loops) != 2 or any(len(loop) != 1 for loop in loops):
            raise ValueError("expected two unsplit circular rims")
        rims = {}
        for loop in loops:
            edge = abs(int(loop[0]))
            if m.getType(1, edge) != "Circle" or m.getBoundary([(1, edge)]):
                raise ValueError("not a closed circle")
            (side,) = set(m.getAdjacencies(1, edge)[0]) - {plane}
            x, y, z = m.occ.getCenterOfMass(1, edge)
            radius = m.occ.getMass(1, edge) / math.tau
            # A circular loop on a tilted end plane is not a Z datum.
            normal = m.getNormal(plane, [0, 0])
            if not math.hypot(*normal[:2]) * radius <= DISTANCE_MM:
                raise ValueError("inclined taper end")
            rims[faces[side]] = (x, y, z, radius)
        x, y, z, radius = rims["Cone"]
        sx, sy, sz, outer = rims["Cylinder"]
        end = "inlet" if abs(z - bounds[2]) <= DISTANCE_MM else "outlet"
        height = bounds[2 if end == "inlet" else 5]
        if not max(abs(z - height), abs(sz - height)) <= DISTANCE_MM:
            raise ValueError("taper does not span stock")
        ends[end] = {
            "center_mm": [x, y],
            "radius_mm": radius,
            "stock_center_mm": [sx, sy],
            "stock_radius_mm": outer,
        }
    return ends


def evaluate(want, actual):
    if not isinstance(actual, dict) or set(actual) != {"inlet", "outlet"}:
        raise ValueError("missing taper ends")
    offsets = []
    for end in actual.values():
        if not isinstance(end, dict) or set(end) != {
            "center_mm",
            "radius_mm",
            "stock_center_mm",
            "stock_radius_mm",
        }:
            raise ValueError("invalid taper rim")
        a, b = end["center_mm"], end["stock_center_mm"]
        if (
            not all(isinstance(v, list) and len(v) == 2 for v in (a, b))
            or not all(
                type(v) in (int, float) and math.isfinite(v)
                for v in [*a, *b, end["radius_mm"], end["stock_radius_mm"]]
            )
            or not 0 < end["radius_mm"] < end["stock_radius_mm"]
        ):
            raise ValueError("invalid taper measurement")
        offsets.extend(
            (
                math.dist(a, b),
                math.dist(a, want["center_mm"]),
                math.dist(b, want["center_mm"]),
            )
        )
    expansion = actual["outlet"]["radius_mm"] - actual["inlet"]["radius_mm"]
    return {
        "status": "pass"
        if max(offsets) <= DISTANCE_MM and expansion > DISTANCE_MM
        else "fail",
        "actual": actual,
        "max_offset_mm": max(offsets),
        "expansion_mm": expansion,
    }
