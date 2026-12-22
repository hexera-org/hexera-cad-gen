"""Measure a STEP-local topology graph and sample possible feature attribution."""

from collections import Counter
from itertools import chain, product
from math import degrees, dist, fsum, isclose, tau

import gmsh
import numpy as np

from .. import bezier
from ..local import margin
from ..sketch import CURVED
from .bores import cylinder


def _samples(face):
    model = gmsh.model
    lo, hi = model.getParametrizationBounds(*face)
    samples = []
    coarse = product((0.5, 0.25, 0.75, 0.125, 0.875), repeat=2)
    # Narrow trims, especially annular faces, can exclude all coarse points.
    fine = (((i + 0.5) / 16, (j + 0.5) / 16) for i, j in product(range(16), repeat=2))
    for f in chain(coarse, fine):
        uv = lo + (hi - lo) * f
        point = model.getValue(*face, uv)
        if not np.isfinite(point).all() or not model.isInside(*face, point):
            continue
        normal = model.getNormal(face[1], uv)
        if isclose(float(np.linalg.norm(normal)), 1, abs_tol=1e-7):
            samples.append((point, normal))
        if len(samples) == 5:
            break
    return samples


def _attribute(samples, steps):
    # These are supporting tools, not authoritative ownership. Coplanar
    # merges can have more than one contributor. Never assign a nearest ID.
    if not samples:
        return {"samples": 0, "candidates": []}
    points, normals = map(np.asarray, zip(*samples, strict=True))
    offsets = normals * 1e-5
    candidates = []
    for i, step in enumerate(steps):
        shape = step["shape"]
        d = margin(points, shape)
        if not np.any(abs(d) < 1e-6):
            continue
        sign = 1 if step["op"] == "add" else -1
        hits = (
            (abs(d) < 1e-6)
            & (sign * margin(points - offsets, shape) > 1e-7)
            & (sign * margin(points + offsets, shape) < -1e-7)
        )
        if hits.any():
            candidates.append(
                {
                    "operation_index": step.get("operation_index", i),
                    "hits": int(hits.sum()),
                }
            )
    return {"samples": len(samples), "candidates": candidates}


def _circle(edge, length):
    """Measure from the STEP curve itself; do not reuse the source bulge."""
    m = gmsh.model
    lo, hi = m.getParametrizationBounds(*edge)
    mid = (lo + hi) / 2
    point = m.getValue(*edge, mid)
    tangent = m.getDerivative(*edge, mid)
    tangent /= np.linalg.norm(tangent)
    curvature = float(m.getCurvature(*edge, mid)[0])
    if not curvature > 0 or not 0 < length * curvature <= tau + 1e-7:
        raise ValueError("invalid circular edge")
    radius = 1 / curvature
    # Stay on the trim. The two tangents must not be parallel, even on
    # closed circles, so use a quarter of the measured parameter range.
    other = m.getDerivative(*edge, mid + (hi - lo) / 4)
    axis = np.cross(tangent, other)
    axis /= np.linalg.norm(axis)
    center = point + radius * np.cross(axis, tangent)
    ends = m.getValue(*edge, [lo[0], hi[0]]).reshape(2, 3) - center
    if (
        not np.isfinite(ends).all()
        or not np.allclose(np.linalg.norm(ends, axis=1), radius, atol=1e-6, rtol=1e-8)
        or not isclose(float(hi[0] - lo[0]), length / radius, abs_tol=1e-7)
    ):
        raise ValueError("circular support mismatch")
    return {
        "center_mm": center.tolist(),
        "axis": axis.tolist(),
        "radius_mm": radius,
        "sweep_deg": degrees(length / radius),
        "midpoint_mm": point.tolist(),
    }


def circles():
    m = gmsh.model
    edges = m.getEntities(1)
    if len(edges) > 4096:
        raise ValueError("circular edge budget exceeded")
    return [
        _circle(edge, m.occ.getMass(*edge))
        for edge in edges
        if m.getType(*edge) == "Circle"
    ]


def circle_page(query):
    rows = circles()
    if "near" in query:
        rows = [
            c
            for c in rows
            if dist(c["center_mm"], query["near"]) <= query["within"] + 1e-6
        ]
    rows.sort(
        key=lambda c: (
            c["center_mm"],
            c["radius_mm"],
            c["midpoint_mm"],
            c["axis"],
            c["sweep_deg"],
        )
    )
    start = query.get("offset", 0)
    return {"total": len(rows), "offset": start, "arcs": rows[start : start + 12]}


def arc_contract(items, values):
    from .language import gauges

    result = []
    for item in gauges(items, values):
        shape = item["shape"]
        if set(item) != {"id", "shape"} or len(shape) != 11 or shape[0] != "arc":
            raise ValueError("expected arc center, axis, midpoint and sweep")
        center, axis, mid = np.array(shape[1:10], float).reshape(3, 3)
        if np.linalg.norm(axis) < 1e-8 or not 0 < shape[10] < 360:
            raise ValueError("invalid arc axis or sweep")
        axis /= np.linalg.norm(axis)
        r = dist(mid, center)
        if not 0.001 <= r <= 10000 or abs((mid - center) @ axis) > 1e-7:
            raise ValueError("invalid arc midpoint")
        result.append(
            {
                "id": item["id"],
                "center_mm": center.tolist(),
                "axis": axis.tolist(),
                "midpoint_mm": mid.tolist(),
                "radius_mm": r,
                "sweep_deg": shape[10],
            }
        )
    if not 1 <= len(result) <= 32 or len({row["id"] for row in result}) != len(result):
        raise ValueError("expected 1..32 unique arc requirements")
    return result


def _matches(target, actual):
    return (
        0 < actual["sweep_deg"] < 360
        and dist(target["center_mm"], actual["center_mm"]) <= 1e-6
        and dist(target["midpoint_mm"], actual["midpoint_mm"]) <= 1e-6
        and abs(target["radius_mm"] - actual["radius_mm"]) <= 1e-6
        and abs(target["sweep_deg"] - actual["sweep_deg"]) <= 1e-6
        and min(
            dist(target["axis"], sign * np.asarray(actual["axis"])) for sign in (-1, 1)
        )
        <= 1e-7
    )


def inspect_arcs(targets):
    measured = circles()
    used = set()
    matches = []
    for target in targets:
        indices = [i for i, row in enumerate(measured) if _matches(target, row)]
        if len(indices) != 1 or indices[0] in used:
            return {"status": "fail", "unmatched": target["id"], "count": len(indices)}
        used.add(indices[0])
        matches.append(measured[indices[0]])
    return {"status": "pass", "matches": matches}


def validate_arcs(targets, check):
    rows = check["matches"]
    if not isinstance(rows, list) or len(rows) != len(targets):
        raise ValueError("incomplete arc measurements")
    for i, (target, actual) in enumerate(zip(targets, rows, strict=True)):
        if not _matches(target, actual) or any(
            _matches(target, other) for j, other in enumerate(rows) if i != j
        ):
            raise ValueError("incorrect or ambiguous arc measurement")


def graph(facts, steps):
    m = gmsh.model
    entities = [m.getEntities(i) for i in range(3)]
    if sum(map(len, entities)) > 10000:
        raise ValueError("topology graph exceeds export limit")
    vertices, edges, faces = entities
    vertex_index = {tag: i for i, (_, tag) in enumerate(vertices)}
    edge_index = {tag: i for i, (_, tag) in enumerate(edges)}
    points = [m.getValue(*vertex, []).tolist() for vertex in vertices]
    curves = []
    routed = any(step["shape"][0] == "sweep" for step in steps)
    rational = len(steps) == 1 and steps[0]["shape"][0] == "nurbs"
    cubic = any(step["shape"][0] in (*bezier.KINDS, "skin") for step in steps)
    curved = routed or any(step["shape"][0] in CURVED for step in steps)
    for edge in edges:
        ends = m.getBoundary([edge], combined=False, oriented=False)
        curves.append(
            {
                "curve": m.getType(*edge),
                "length_mm": m.occ.getMass(*edge),
                "vertices": [vertex_index[tag] for _, tag in ends],
                "face_uses": [],
            }
        )
        if curved and curves[-1]["curve"] == "Circle":
            curves[-1]["circle"] = _circle(edge, curves[-1]["length_mm"])
        if cubic and curves[-1]["curve"] == "BSpline":
            from .cubics import read

            curves[-1]["cubic_controls_mm"] = read(edge)
        if rational:
            from ..nurbs import edge_samples

            curves[-1]["nurbs_samples"] = edge_samples(edge)
    surfaces = []
    for i, face in enumerate(faces):
        kind = m.getType(*face)
        _, wires = m.occ.getCurveLoops(face[1])
        loops = [[edge_index[abs(int(tag))] for tag in wire] for wire in wires]
        for loop in loops:
            for index in loop:
                curves[index]["face_uses"].append(i)
        samples = _samples(face)
        item = {
            "surface": kind,
            "area_mm2": m.occ.getMass(*face),
            "centroid_mm": m.occ.getCenterOfMass(*face),
            "loops": loops,
            "occ_bounds_mm": m.getBoundingBox(*face),
            "sampled_support": _attribute(samples, steps),
        }
        if samples:
            point, normal = samples[0]
            item.update(sample_mm=point.tolist(), normal=normal.tolist())
        if kind == "Cylinder":
            item["cylinder"] = cylinder(face)
        if routed and kind == "Torus":
            from .routes import torus

            item["torus"] = torus(face)
        surfaces.append(item)
    if (
        len(faces) != facts["faces"]
        or not isclose(
            fsum(s["area_mm2"] for s in surfaces), facts["area_mm2"], rel_tol=1e-9
        )
        or any(len(c["face_uses"]) != 2 for c in curves)
    ):
        raise ValueError("inconsistent STEP graph")
    return {
        "vertices_mm": points,
        "edges": curves,
        "faces": surfaces,
        "surface_counts": dict(Counter(s["surface"] for s in surfaces)),
        "curve_counts": dict(Counter(c["curve"] for c in curves)),
        "faces_with_support": sum(
            bool(f["sampled_support"]["candidates"]) for f in surfaces
        ),
    }
