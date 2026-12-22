"""Validate full circular sections and trimmed bend faces on imported STEP."""

import math

import numpy as np

from .. import sweep
from ..strict import key


def torus(face):
    """Measure orientation from a surface normal, not the named feature."""
    import gmsh

    m = gmsh.model
    props = m.getEntityProperties(*face)[1]
    if len(props) != 8 or not np.isfinite(props).all() or not props[6] > props[7] > 0:
        raise ValueError("unsupported torus")
    axis = props[3:6]
    if abs(np.linalg.norm(axis) - 1) > 1e-7:
        raise ValueError("invalid torus axis")
    lo, hi = m.getParametrizationBounds(*face)
    uv = (lo + hi) / 2
    offset = m.getValue(*face, uv) - props[:3]
    radial = offset - axis * (axis @ offset)
    radial /= np.linalg.norm(radial)
    normal = m.getNormal(face[1], uv)
    sign = float(normal @ (offset - props[6] * radial) / props[7])
    if not math.isclose(abs(sign), 1, abs_tol=1e-6):
        raise ValueError("unknown torus orientation")
    return {
        "center_mm": props[:3].tolist(),
        "axis": axis.tolist(),
        "major_mm": float(props[6]),
        "minor_mm": float(props[7]),
        "inward": sign < 0,
    }


def contract(items, values):
    """Bend, center XYZ, plane normal, unit radial at mid-bend, radii, angle, inward flag."""
    from .language import gauges

    targets = []
    resolved = gauges(items, values)
    for item in resolved:
        shape = item["shape"]
        if item.keys() != {"id", "shape"} or len(shape) != 14 or shape[0] != "bend":
            raise ValueError("invalid bend contract")
        center, axis, radial = np.array(shape[1:10], float).reshape(3, 3)
        major, minor, angle, inward = shape[10:]
        if (
            abs(np.linalg.norm(axis) - 1) > 1e-8
            or abs(np.linalg.norm(radial) - 1) > 1e-8
            or abs(axis @ radial) > 1e-8
            or not 0.001 <= minor < major
            or not 0 < angle < 180
            or type(inward) is not int
            or inward not in (0, 1)
        ):
            raise ValueError("invalid bend frame or dimensions")
        targets.append(
            _bend(center, axis, radial, major, minor, math.radians(angle), bool(inward))
        )
    if not 1 <= len(targets) <= 16 or len({t["id"] for t in resolved}) != len(resolved):
        raise ValueError("expected 1..16 distinct bend requirements")
    return targets


def _bend(center, axis, radial, major, minor, angle, inward):
    # The outer side contributes more area than the inside of a bend.
    distance = (major + minor**2 / (2 * major)) * math.sin(angle / 2) / (angle / 2)
    return {
        "kind": "Torus",
        "center_mm": center.tolist(),
        "axis": axis.tolist(),
        "major_mm": major,
        "minor_mm": minor,
        "inward": inward,
        "centroid_mm": (center + radial * distance).tolist(),
        "area_mm2": math.tau * minor * major * angle,
        "span_rad": [angle, math.tau],
    }


def targets(shape):
    pieces = sweep.route(shape)
    outer, inner = shape[4:6]
    result = []
    for p in pieces:
        for r in (outer, inner):
            if not r:
                continue
            if isinstance(p, sweep.Bend):
                result.append(
                    _bend(
                        p.center,
                        p.normal,
                        p.direction(p.angle / 2),
                        p.radius,
                        r,
                        p.angle,
                        r == inner,
                    )
                )
            else:
                result.append(
                    {
                        "kind": "Cylinder",
                        "axis": p.tangent.tolist(),
                        "inward": r == inner,
                        "diameter_mm": 2 * r,
                        "area_mm2": math.tau * r * p.length,
                        "centroid_mm": ((p.start + p.end) / 2).tolist(),
                        "span_rad_mm": [math.tau, p.length],
                    }
                )
    for point, normal in (
        (pieces[0].start, -pieces[0].tangent),
        (pieces[-1].end, pieces[-1].tangent),
    ):
        result.append(
            {
                "kind": "Plane",
                "normal": normal.tolist(),
                "centroid_mm": point.tolist(),
                "loops": 2 if inner else 1,
                "area_mm2": math.pi * (outer - inner) * (outer + inner),
            }
        )
    return result


def _read(face):
    import gmsh

    from .bores import cylinder

    m = gmsh.model
    kind = m.getType(*face)
    lo, hi = m.getParametrizationBounds(*face)
    row = {
        "kind": kind,
        "area_mm2": m.occ.getMass(*face),
        "centroid_mm": list(m.occ.getCenterOfMass(*face)),
    }
    if kind == "Torus":
        row.update(**torus(face), span_rad=(hi - lo).tolist())
    elif kind == "Cylinder":
        row.update(**cylinder(face), span_rad_mm=(hi - lo).tolist())
        del row["axis_point_mm"]
    elif kind == "Plane":
        row.update(
            normal=m.getNormal(face[1], (lo + hi) / 2).tolist(),
            loops=len(m.occ.getCurveLoops(face[1])[0]),
        )
    return row


def _matches(want, actual):
    if not isinstance(actual, dict) or actual.keys() != want.keys():
        return False
    for field, value in want.items():
        observed = actual[field]
        if field in ("kind", "inward", "loops"):
            if type(value) is not type(observed) or value != observed:
                return False
        elif isinstance(value, list):
            if (
                not isinstance(observed, list)
                or len(observed) != len(value)
                or not all(
                    type(v) in (int, float) and math.isfinite(v) for v in observed
                )
            ):
                return False
            error = math.dist(value, observed)
            if field == "axis":
                error = min(error, math.dist(value, [-v for v in observed]))
            if error > 1e-6:
                return False
        elif type(observed) not in (int, float) or not math.isclose(
            value, observed, rel_tol=1e-8 if field == "area_mm2" else 0, abs_tol=1e-7
        ):
            return False
    return True


def inspect(required, *, complete=False):
    import gmsh

    faces = gmsh.model.getEntities(2)
    if len(faces) > 512:
        return {"status": "unverified"}
    if complete and len(faces) != len(required):
        return {"status": "unverified", "unexpected_faces": True}
    measured = [
        _read(f) for f in faces if complete or gmsh.model.getType(*f) == "Torus"
    ]
    used = set()
    rows = []
    for i, target in enumerate(required):
        matches = [j for j, row in enumerate(measured) if _matches(target, row)]
        if len(matches) != 1 or matches[0] in used:
            return {
                "status": "unverified" if complete else "fail",
                "target_index": i,
                "matches": len(matches),
            }
        used.add(matches[0])
        rows.append(measured[matches[0]])
    return {"status": "pass", "faces": rows}


def validate(required, report):
    rows = report["faces"]
    if (
        report["status"] != "pass"
        or not isinstance(rows, list)
        or len(rows) != len(required)
    ):
        raise ValueError("incomplete path measurements")
    for i, target in enumerate(required):
        if [j for j, row in enumerate(rows) if _matches(target, row)] != [i]:
            raise ValueError("mismatched route measurement")


def standalone(steps):
    return len(steps) == 1 and steps[0]["shape"][0] == "sweep"


def validate_sweep(shape, facts, report):
    required = targets(shape)
    validate(required, report)
    metrics = sweep.properties(shape)
    if (
        facts["faces"] != len(required)
        or facts["boundary_euler"] != (0 if shape[5] else 2)
        or facts["shells"] != 1
        or math.dist(metrics["bounds"], facts["bounds"]) > 1e-6
        or any(
            not math.isclose(metrics[k], facts[k], rel_tol=1e-7)
            for k in ("volume_mm3", "area_mm2")
        )
    ):
        raise ValueError("inconsistent standalone route")


def verify_trace(step, record):
    if step["shape"][0] == "sweep":
        if key(record["sweep"]) != key(sweep.properties(step["shape"])):
            raise ValueError("changed route properties")
    elif "sweep" in record:
        raise ValueError("unexpected sweep evidence")
