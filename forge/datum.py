"""Measure a single, vertical rectangular recess from STEP topology in mm."""

import math

import gmsh
import numpy as np

from .program import number

DISTANCE_MM = 1e-7
ANGLE_DEG = 1e-7
AREA_REL = 1e-7


def validate(datum, bounds):
    if not isinstance(datum, dict) or set(datum) != {
        "center_mm",
        "floor_z_mm",
        "angle_deg",
    }:
        raise ValueError("invalid rectangular pocket contract")
    center = datum["center_mm"]
    if (
        not isinstance(center, list)
        or len(center) != 2
        or not all(bounds[i] < number(v) < bounds[i + 3] for i, v in enumerate(center))
        or not bounds[2] < number(datum["floor_z_mm"]) < bounds[5]
        or not -180 <= number(datum["angle_deg"]) <= 180
    ):
        raise ValueError("invalid rectangular pocket datum")


def vertices(face):
    model = gmsh.model
    if model.getType(2, face) != "Plane":
        raise ValueError("non-planar pocket surface")
    edges = model.getBoundary([(2, face)], oriented=False)
    if len(edges) != 4 or any(model.getType(*edge) != "Line" for edge in edges):
        raise ValueError("expected four straight pocket edges")
    corners = {
        tag for _, tag in model.getBoundary([(2, face)], recursive=True, oriented=False)
    }
    if len(corners) != 4:
        raise ValueError("ambiguous pocket corners")
    return corners


def measure(bounds):
    """Identify the floor, then follow its four walls to the top rim.

    Supported topology: one flat bottom, four rectangular walls, one rim
    inside a single planar top. Reject split, drafted or ambiguous cases.
    """
    m = gmsh.model
    points = {tag: m.getValue(0, tag, []) for _, tag in m.getEntities(0)}
    faces = [tag for _, tag in m.getEntities(2)]
    if len(faces) > 256 or any(not np.isfinite(p).all() for p in points.values()):
        raise ValueError("unsupported pocket model")
    horizontal = []
    tops = []
    for face in faces:
        if m.getType(2, face) != "Plane":
            continue
        z = [
            points[t][2]
            for _, t in m.getBoundary([(2, face)], recursive=True, oriented=False)
        ]
        if not z or max(z) - min(z) > DISTANCE_MM:
            continue
        if abs(z[0] - bounds[5]) <= DISTANCE_MM:
            tops.append(face)
        elif bounds[2] + DISTANCE_MM < z[0] < bounds[5] - DISTANCE_MM:
            horizontal.append(face)
    if len(horizontal) != 1 or len(tops) != 1:
        raise ValueError("expected one interior floor and one top")
    floor = horizontal[0]
    base = vertices(floor)
    rim = set()
    lengths = []
    for _, edge in m.getBoundary([(2, floor)], oriented=False):
        neighbors = set(m.getAdjacencies(1, edge)[0]) - {floor}
        if len(neighbors) != 1:
            raise ValueError("ambiguous pocket wall")
        wall = neighbors.pop()
        bottom = {t for _, t in m.getBoundary([(1, edge)], oriented=False)}
        corners = vertices(wall)
        upper = corners - bottom
        if len(upper) != 2 or not bottom <= base or not bottom <= corners:
            raise ValueError("invalid pocket wall incidence")
        for t in bottom:
            if not any(
                np.linalg.norm(points[u] - [*points[t][:2], bounds[5]]) <= DISTANCE_MM
                for u in upper
            ):
                raise ValueError("wall is not a vertical extrusion")
        upper_edges = [
            e
            for _, e in m.getBoundary([(2, wall)], oriented=False)
            if tops[0] in m.getAdjacencies(1, e)[0]
        ]
        if len(upper_edges) != 1:
            raise ValueError("missing pocket rim")
        rim.update(upper_edges)
        a, b = sorted(bottom)
        diff = points[a][:2] - points[b][:2]
        lengths.append(
            (
                float(np.linalg.norm(diff)),
                math.degrees(math.atan2(diff[1], diff[0])) % 180,
            )
        )
    loops = m.occ.getCurveLoops(tops[0])[1]
    if (
        len(loops) != 2
        or len(rim) != 4
        or not any(set(map(abs, loop)) == rim for loop in loops)
    ):
        raise ValueError("ambiguous top contour")
    lengths.sort()
    short, long = lengths[0][0], lengths[-1][0]
    angle = lengths[-1][1]
    if short <= DISTANCE_MM or long - short <= DISTANCE_MM:
        raise ValueError("no unique long axis")
    for i, (size, orientation) in enumerate(lengths):
        if (
            abs(size - (short if i < 2 else long)) > DISTANCE_MM
            or abs(math.remainder(orientation - angle - (90 if i < 2 else 0), 180))
            > ANGLE_DEG
        ):
            raise ValueError("non-rectangular floor")
    center = np.mean([points[k] for k in sorted(base)], axis=0)
    return {
        "center_mm": center[:2].tolist(),
        "floor_z_mm": float(center[2]),
        "angle_deg": angle,
        "long_mm": long,
        "short_mm": short,
    }


def evaluate(want, actual):
    if (
        not isinstance(actual, dict)
        or set(actual)
        != {"center_mm", "floor_z_mm", "angle_deg", "long_mm", "short_mm"}
        or not isinstance(actual["center_mm"], list)
        or len(actual["center_mm"]) != 2
        or not all(
            type(v) in (int, float) and math.isfinite(v)
            for v in [
                *actual["center_mm"],
                actual["floor_z_mm"],
                actual["angle_deg"],
                actual["long_mm"],
                actual["short_mm"],
            ]
        )
        or not 0 <= actual["angle_deg"] < 180
        or not 0 < actual["short_mm"] < actual["long_mm"]
    ):
        raise ValueError("invalid pocket measurement")
    delta = abs(math.remainder(actual["angle_deg"] - want["angle_deg"], 180))
    offset = math.dist(want["center_mm"], actual["center_mm"])
    height = abs(actual["floor_z_mm"] - want["floor_z_mm"])
    return {
        "status": "pass"
        if delta <= ANGLE_DEG and max(offset, height) <= DISTANCE_MM
        else "fail",
        "actual": actual,
        "angle_error_deg": delta,
        "center_error_mm": offset,
        "floor_error_mm": height,
    }


def mesh_coverage(points, surface, actual, top):
    """Check the five planar STEP patches on the oriented, audited MSH skin.

    Only count triangles entirely on an expected rectangle, facing the void.
    On a non-overlapping skin, their projected area must cover that rectangle.
    """
    angle = math.radians(actual["angle_deg"])
    c, s = math.cos(angle), math.sin(angle)
    center = [*actual["center_mm"], actual["floor_z_mm"]]
    half = np.array(
        [actual["long_mm"] / 2, actual["short_mm"] / 2, (top - center[2]) / 2]
    )
    if np.min(half) <= DISTANCE_MM:
        raise ValueError("degenerate mesh pocket")
    local = (points - center) @ np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
    local[:, 2] -= half[2]
    triangles = local[surface]
    a, b, d = triangles.transpose(1, 0, 2)
    area_vectors = np.cross(b - a, d - a) / 2
    within = (np.abs(triangles) <= half + DISTANCE_MM).all(axis=(1, 2))
    areas = []
    for axis, sign in ((0, -1), (0, 1), (1, -1), (1, 1), (2, -1)):
        planar = (np.abs(triangles[:, :, axis] - sign * half[axis]) <= DISTANCE_MM).all(
            axis=1
        )
        normal = -sign * area_vectors[:, axis]
        covered = float(normal[within & planar & (normal > 0)].sum())
        expected = float(4 * np.prod(np.delete(half, axis)))
        if not math.isfinite(covered):
            raise ValueError("invalid mesh pocket area")
        areas.append({"required_mm2": expected, "covered_mm2": covered})
    return patch_verdict(areas, actual, top)


def patch_verdict(areas, actual, top):
    long, short = actual["long_mm"], actual["short_mm"]
    height = top - actual["floor_z_mm"]
    expected = [short * height] * 2 + [long * height] * 2 + [long * short]
    if not isinstance(areas, list) or len(areas) != 5:
        raise ValueError("missing pocket patch")
    for patch, size in zip(areas, expected, strict=True):
        if (
            not isinstance(patch, dict)
            or set(patch) != {"required_mm2", "covered_mm2"}
            or not all(
                type(v) in (int, float) and math.isfinite(v) and v >= 0
                for v in patch.values()
            )
            or size <= 0
            or not math.isclose(patch["required_mm2"], size, rel_tol=1e-12)
        ):
            raise ValueError("invalid pocket patch area")
    peak = max(abs(a["covered_mm2"] / a["required_mm2"] - 1) for a in areas)
    return {
        "patches": areas,
        "max_relative_error": peak,
        "status": "pass" if peak <= AREA_REL else "review",
    }
