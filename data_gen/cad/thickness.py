"""Local normal wall requirements on final STEP material, independent of shell history."""

import math

import gmsh
import numpy as np

from ..program import number
from . import walls
from .language import gauges


def contract(items, values):
    rows = gauges(items, values, preview=True)
    if not rows or len({row["id"] for row in rows}) != len(rows):
        raise ValueError("expected distinct wall probes")
    targets = []
    for row in rows:
        shape = row["shape"]
        if (
            row.keys() != {"id", "shape", "tolerance_mm"}
            or len(shape) != 8
            or shape[0] != "wall"
        ):
            raise ValueError("invalid wall probe")
        axis = np.array(shape[4:7], float)
        tol = number(row["tolerance_mm"])
        size = shape[7]
        if math.hypot(*axis) < 1e-8 or not 0 <= tol <= size - 0.001:
            raise ValueError("invalid wall direction or range")
        targets.append(
            {
                "start_mm": shape[1:4],
                "direction": (axis / math.hypot(*axis)).tolist(),
                "thickness_mm": size,
                "tolerance_mm": tol,
            }
        )
    return targets


def _support(faces, p, normal):
    matches = []
    for f in faces:
        n = walls._normal(f, p)
        if n is not None:
            matches.append(n)
    if len(matches) != 1 or math.dist(matches[0], normal) > 1e-5:
        return None
    return matches[0].tolist()


def _measure(body, faces, target):
    m = gmsh.model
    occ = m.occ
    p = np.array(target["start_mm"], float)
    d = np.array(target["direction"])
    size = target["thickness_mm"]
    pad = 0.0001
    # Both ends must terminate in empty space. Reject interruptions and
    # clipping at the line endpoint, even if the total length looks right.
    normal = _support(faces, p, -d)
    if normal is None:
        return {"missing_start": True}
    limit = size + target["tolerance_mm"] + pad
    line = occ.addLine(occ.addPoint(*(p - pad * d)), occ.addPoint(*(p + limit * d)))
    parts, _ = occ.intersect([(1, line)], occ.copy([body]))
    try:
        if len(parts) != 1 or parts[0][0] != 1:
            return {"intervals": len(parts)}
        length = occ.getMass(*parts[0])
        if not math.isfinite(length) or length <= 0:
            raise ValueError("invalid interval")
        q = p + length * d
        if (
            length >= limit - walls.EPS
            or math.dist(occ.getCenterOfMass(*parts[0]), (p + q) / 2) > walls.EPS
        ):
            return {"clipped_interval": True}
        other = _support(faces, q, d)
        if other is None or [
            m.isInside(*body, pt)
            for pt in (p - pad * d, p + pad * d, (p + q) / 2, q - pad * d, q + pad * d)
        ] != [0, 1, 1, 1, 0]:
            return {"missing_end": True}
        return {
            "start_mm": p.tolist(),
            "end_mm": q.tolist(),
            "measured_mm": length,
            "start_normal": normal,
            "end_normal": other,
        }
    finally:
        if parts:
            occ.remove(parts, recursive=True)


def _matches(target, row):
    length = row.get("measured_mm")
    if (
        type(length) not in (int, float)
        or not math.isfinite(length)
        or abs(length - target["thickness_mm"]) > target["tolerance_mm"] + walls.EPS
    ):
        return False
    p = target["start_mm"]
    d = np.array(target["direction"])
    for field, expected, tol in (
        ("start_mm", p, walls.EPS),
        ("end_mm", p + length * d, walls.EPS),
        ("start_normal", -d, 1e-5),
        ("end_normal", d, 1e-5),
    ):
        v = row[field]
        if (
            not isinstance(v, list)
            or len(v) != 3
            or not all(type(x) in (int, float) and math.isfinite(x) for x in v)
            or math.dist(v, expected) > tol
        ):
            return False
    return True


def inspect(targets):
    (body,) = gmsh.model.getEntities(3)
    faces = gmsh.model.getEntities(2)
    if len(faces) * len(targets) > 2048:
        return {"status": "unverified"}
    rows = [_measure(body, faces, t) for t in targets]
    ok = all(_matches(t, r) for t, r in zip(targets, rows, strict=True))
    return {"status": "pass" if ok else "fail", "measurements": rows}


def validate(targets, report):
    rows = report["measurements"]
    if (
        report["status"] != "pass"
        or not isinstance(rows, list)
        or len(rows) != len(targets)
        or not all(
            isinstance(r, dict) and _matches(t, r)
            for t, r in zip(targets, rows, strict=True)
        )
    ):
        raise ValueError("invalid wall evidence")
