"""Measure complete cubic trims on imported STEP, including turned seams."""

import math

import numpy as np

from .. import bezier


def standalone(steps):
    return len(steps) == 1 and steps[0]["shape"][0] in bezier.KINDS


def contract(items, values):
    from ..program import number
    from .language import gauges

    rows = gauges(items, values, preview=True)
    if not rows or len({row["id"] for row in rows}) != len(rows):
        raise ValueError("expected distinct cubic requirements")
    result = []
    for row in rows:
        s = row["shape"]
        if (
            row.keys() - {"minimum_radius_mm"} != {"id", "shape"}
            or len(s) != 13
            or s[0] != "cubic"
        ):
            raise ValueError("expected four cubic control points")
        radius = number(row.get("minimum_radius_mm", 0.001))
        if radius < 0.001:
            raise ValueError("invalid cubic radius floor")
        points = np.array(s[1:], float).reshape(4, 3)
        if min(
            math.dist(points[i], points[j]) for i, j in ((0, 1), (2, 3), (0, 3))
        ) < 0.001 or max(
            np.linalg.norm(
                np.cross(points[1:3] - points[0], points[3] - points[0]), axis=1
            )
        ) < 0.001 * math.dist(points[0], points[3]):
            raise ValueError("degenerate cubic requirement")
        result.append({"controls_mm": points.tolist(), "minimum_radius_mm": radius})
    return result


def targets(shape):
    origin = np.asarray(shape[1:4])
    basis = bezier.frame(shape)
    result = []
    for p in bezier.parse(shape)[0]:
        if len(p) == 4:
            controls = origin + p @ basis[:, :2].T
            result.append(controls.tolist())
            if shape[0] != "bezierturn":
                result.append((controls + basis[:, 2] * shape[4]).tolist())
    return result


def read(edge):
    """Reconstruct poles from endpoint jets; verify the interior separately."""
    import gmsh

    m = gmsh.model
    lo, hi = (float(x[0]) for x in m.getParametrizationBounds(*edge))
    if not math.isfinite(hi - lo) or not hi > lo:
        raise ValueError("invalid curve interval")
    t = np.linspace(0, 1, 17)
    params = lo + (hi - lo) * t
    points = m.getValue(*edge, params).reshape(-1, 3)
    tangents = m.getDerivative(*edge, params).reshape(-1, 3) * (hi - lo)
    a, b = points[0], points[-1]
    controls = np.array([a, a + tangents[0] / 3, b - tangents[-1] / 3, b])
    if not np.isfinite(controls).all():
        raise ValueError("invalid STEP control points")
    c = bezier._power(controls)
    if not np.allclose(
        bezier._value(c, t).T, points, rtol=0, atol=1e-7
    ) or not np.allclose(
        bezier._value(np.polynomial.polynomial.polyder(c), t).T,
        tangents,
        rtol=0,
        atol=1e-7,
    ):
        return None
    return controls.tolist()


def matches(want, actual):
    if (
        not isinstance(actual, list)
        or len(actual) != 4
        or any(
            not isinstance(p, list)
            or len(p) != 3
            or not all(type(v) in (int, float) and math.isfinite(v) for v in p)
            for p in actual
        )
    ):
        return False
    return any(
        all(math.dist(a, b) <= 1e-6 for a, b in zip(want, candidate, strict=True))
        for candidate in (actual, actual[::-1])
    )


def radius_check(controls, radius):
    """Screen the whole reconstructed 3D polynomial, not just its samples."""
    # Work on the quadratic velocity polygon, not successive differences
    # of nearly coincident world positions. The convex hull of all six
    # velocity x acceleration pairs bounds the numerator of curvature.
    stack = [(3 * np.diff(controls, axis=0), 0)]
    for _ in range(2048):
        if not stack:
            return "pass"
        v, depth = stack.pop()
        a = 2 * np.diff(v, axis=0) * 2**depth
        cross = np.linalg.norm(np.cross(v[:, None, :], a), axis=2)
        speed = np.linalg.norm(v, axis=1)
        if any(
            speed[i] < 1e-10 or speed[i] ** 3 < radius * cross[i, i] * (1 - 1e-12)
            for i in (0, -1)
        ):
            return "fail"
        axis = v[0] + 2 * v[1] + v[2]
        length = math.hypot(*axis)
        if length > 0 and min(v @ (axis / length)) ** 3 > radius * cross.max() * (
            1 + 1e-12
        ):
            continue
        if depth >= 24:
            return "unverified"
        left, right = (v[1:] + v[:-1]) / 2
        mid = (left + right) / 2
        stack.extend(
            [
                (np.array([v[0], left, mid]), depth + 1),
                (np.array([mid, right, v[-1]]), depth + 1),
            ]
        )
    return "unverified"


def inspect(required, *, complete=False):
    import gmsh

    m = gmsh.model
    edges = [e for e in m.getEntities(1) if m.getType(*e) == "BSpline"]
    if len(edges) > 256 or (complete and len(edges) != len(required)):
        return {"status": "unverified"}
    measured = [read(e) for e in edges]
    rows = []
    used = set()
    for i, request in enumerate(required):
        target = request if complete else request["controls_mm"]
        hits = [j for j, row in enumerate(measured) if matches(target, row)]
        if len(hits) != 1 or hits[0] in used:
            return {
                "status": "unverified" if complete else "fail",
                "target_index": i,
                "matches": len(hits),
            }
        used.add(hits[0])
        rows.append(measured[hits[0]])
        if not complete:
            status = radius_check(rows[-1], request["minimum_radius_mm"])
            if status != "pass":
                return {
                    "status": status,
                    "target_index": i,
                    "radius_screen": status,
                    "controls_mm": rows,
                }
    return {"status": "pass", "controls_mm": rows}


def validate(required, report, *, complete=False):
    rows = report.get("controls_mm")
    if (
        report.get("status") != "pass"
        or not isinstance(rows, list)
        or len(rows) != len(required)
    ):
        raise ValueError("incomplete cubic measurements")
    for i, request in enumerate(required):
        target = request if complete else request["controls_mm"]
        if [j for j, row in enumerate(rows) if matches(target, row)] != [i]:
            raise ValueError("incorrect cubic trim")
        if (
            not complete
            and radius_check(rows[i], request["minimum_radius_mm"]) != "pass"
        ):
            raise ValueError("cubic radius not verified")


def validate_solid(shape, facts, report):
    validate(targets(shape), report, complete=True)
    metrics = bezier.properties(shape)
    turned = shape[0] == "bezierturn"
    if (
        facts["faces"] != len(bezier.layout(shape)) + (0 if turned else 2)
        or facts["shells"] != 1
        or facts["boundary_euler"] != (0 if turned else 2)
        or not math.dist(metrics["bounds"], facts["bounds"]) <= 1e-6
        or not math.dist(metrics["center_mm"], facts["center_mm"]) <= 1e-6
        or not math.isclose(metrics["volume_mm3"], facts["volume_mm3"], rel_tol=1e-8)
        or not math.isclose(metrics["area_mm2"], facts["area_mm2"], rel_tol=1e-7)
    ):
        raise ValueError("cubic solid measurement mismatch")
