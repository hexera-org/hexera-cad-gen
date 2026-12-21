"""Geometric selection and verification for isolated, convex right-angle rails."""

from math import dist, fsum, isclose, pi, sqrt

import gmsh
import numpy as np

OPS = ("fillet", "chamfer")
EPS = 1e-6


class FinishError(ValueError):
    def __init__(self, code, **details):
        super().__init__(code)
        self.details = {code: True, **details}


def selector(shape):
    """Validated literal form: [edges,size,dx,dy,dz,count,(cx,cy,cz,within)]."""
    if (
        len(shape) not in (6, 10)
        or shape[0] != "edges"
        or shape[1] < 0.001
        or type(shape[5]) is not int
        or not 1 <= shape[5] <= 16
        or np.linalg.norm(shape[2:5]) < 1e-8
        or (len(shape) == 10 and shape[9] < 0)
    ):
        raise ValueError("invalid edge selector")


def _normal(tag):
    normal = gmsh.model.getNormal(int(tag), [0, 0])
    if not isclose(float(np.linalg.norm(normal)), 1, abs_tol=1e-9):
        raise FinishError("invalid_normal")
    return normal


def face_properties(face, query):
    """Query a trimmed surface by oriented planar support and boundary loops."""
    if "normal" in query and gmsh.model.getType(*face) != "Plane":
        return None
    loops = len(gmsh.model.occ.getCurveLoops(face[1])[1])
    if query.get("loops", loops) != loops:
        return None
    result = {"loops": loops}
    if gmsh.model.getType(*face) == "Plane":
        n = _normal(face[1])
        if "normal" in query:
            axis = np.array(query["normal"], dtype=float)
            if dist(n, axis / np.linalg.norm(axis)) > 1e-8:
                return None
        result["normal"] = n.tolist()
    return result


def same_selection(nominal, current):
    """Require a unique match by supporting plane directions, never nearest tag."""
    if len(nominal) != len(current):
        return False
    for ref in nominal:
        for group in (nominal, current):
            matches = [
                rail
                for rail in group
                if all(dist(ref[k], rail[k]) <= 1e-7 for k in ("inward_u", "inward_v"))
            ]
            if len(matches) != 1:
                return False
    return True


def _candidates(direction, near, within):
    m = gmsh.model
    (body,) = m.getEntities(3)
    axis = np.asarray(direction, dtype=float)
    axis /= np.linalg.norm(axis)
    edges = m.getEntities(1)
    if len(edges) > 4096:
        raise FinishError("edge_budget_exceeded")
    for edge in edges:
        if m.getType(*edge) != "Line":
            continue
        ends = m.getBoundary([edge], combined=False, oriented=False)
        if len(ends) != 2:
            continue
        p, q = (m.getValue(*v, []) for v in ends)
        length = dist(p, q)
        if length < 0.001:
            continue
        t = (q - p) / length
        if np.linalg.norm(np.cross(t, axis)) > 1e-8:
            continue
        if t @ axis < 0:
            p, q, t = q, p, -t
        middle = (p + q) / 2
        if near is not None and dist(middle, near) > within + EPS:
            continue
        faces = m.getAdjacencies(*edge)[0]
        if len(faces) != 2 or any(m.getType(2, int(f)) != "Plane" for f in faces):
            continue
        a, b = (-_normal(f) for f in faces)
        if abs(a @ b) > 1e-8 or max(abs(t @ a), abs(t @ b)) > 1e-8:
            continue
        if np.cross(a, b) @ t < 0:
            a, b = b, a
        # Three material quadrants would be an internal (concave) corner.
        if not m.isInside(*body, middle + 1e-4 * (a + b)) or any(
            m.isInside(*body, middle + 1e-4 * offset)
            for offset in (a - b, b - a, -a - b)
        ):
            continue
        row = {
            "start_mm": p.tolist(),
            "end_mm": q.tolist(),
            "midpoint_mm": middle.tolist(),
            "inward_u": a.tolist(),
            "inward_v": b.tolist(),
            "length_mm": length,
        }
        yield row, edge[1], int(faces[0])


def candidates(direction, near=None, within=None):
    return sorted(
        _candidates(direction, near, within), key=lambda item: item[0]["midpoint_mm"]
    )


def page(query):
    matches = candidates(query["direction"], query.get("near"), query.get("within"))
    start = query.get("offset", 0)
    return {
        "total": len(matches),
        "offset": start,
        "edges": [r for r, _, _ in matches[start : start + 12]],
    }


def _frame(rail):
    p = np.array(rail["start_mm"])
    a, b = np.array(rail["inward_u"]), np.array(rail["inward_v"])
    return p, a, b, np.cross(a, b)


def _volume(op, r, rails):
    factor = 1 - pi / 4 if op == "fillet" else 0.5
    return factor * r * r * fsum(row["length_mm"] for row in rails)


def apply(bodies, step):
    if len(bodies) != 1:
        raise FinishError("expected_single_body")
    m = gmsh.model
    occ = m.occ
    occ.synchronize()
    shape = step["shape"]
    r, count = shape[1], shape[5]
    matches = candidates(
        shape[2:5], shape[6:9] if len(shape) == 10 else None, shape[-1]
    )
    if len(matches) != count:
        raise FinishError("edge_count_mismatch", matched=len(matches), expected=count)
    rails, tags, faces = map(list, zip(*matches, strict=True))
    for i, rail in enumerate(rails):
        p, a, b, t = _frame(rail)
        length = rail["length_mm"]
        for other in rails[:i]:
            v = np.array(other["start_mm"]) - p
            if (
                np.linalg.norm(np.cross(v, t)) <= 2 * r + EPS
                and -other["length_mm"] <= v @ t <= length
            ):
                raise FinishError("overlapping_finishes")
        # Only full-length prismatic corners terminating at square end caps.
        for end, sign in ((p, 1), (np.array(rail["end_mm"]), -1)):
            inside = end + sign * t * min(1e-4, length / 10)
            outside = 2 * end - inside
            for offset in (a + b, a + 0.1 * b, 0.1 * a + b):
                if not m.isInside(*bodies[0], inside + r * offset) or m.isInside(
                    *bodies[0], outside + r * offset
                ):
                    raise FinishError("insufficient_corner_stock", edge_index=i)
    before = occ.getMass(*bodies[0])
    try:
        if step["op"] == "fillet":
            finished = occ.fillet([bodies[0][1]], tags, [r])
        else:
            finished = occ.chamfer([bodies[0][1]], tags, faces, [r])
    except Exception as exc:
        raise FinishError("kernel_finish_failed") from exc
    if (
        len(finished) != 1
        or finished[0][0] != 3
        or not isclose(
            before - occ.getMass(*finished[0]),
            _volume(step["op"], r, rails),
            rel_tol=1e-7,
            abs_tol=1e-7,
        )
    ):
        raise FinishError("unexpected_finish_volume")
    return finished, rails


def tools(trace):
    """Convert selected rails to analytical cutters for the independent checks."""
    if not trace or trace[-1]["op"] not in OPS:
        return trace
    step = trace[-1]
    result = list(trace[:-1])
    for rail in step["selected_edges"]:
        p, a, b, _ = _frame(rail)
        result.append(
            {
                "op": "cut",
                "shape": [
                    "corner_" + step["op"],
                    *p.tolist(),
                    *a.tolist(),
                    *b.tolist(),
                    rail["length_mm"],
                    step["shape"][1],
                ],
                "operation_index": len(trace) - 1,
            }
        )
    return result


def validate_evidence(step, record, evidence):
    shape = step["shape"]
    rails = record["selected_edges"]
    if (
        not isinstance(rails, list)
        or len(rails) != shape[5]
        or evidence["status"] != "pass"
        or type(evidence["matched_faces"]) is not int
        or evidence["matched_faces"] != len(rails)
        or evidence["excess_mm3"] != 0
        or evidence["missing_mm3"] != 0
    ):
        raise ValueError("invalid finish verification")
    expected = _volume(step["op"], shape[1], rails)
    for value in (
        -record["delta_mm3"],
        evidence["expected_removed_mm3"],
        evidence["removed_mm3"],
    ):
        if not value > 0 or not isclose(value, expected, rel_tol=1e-7, abs_tol=1e-7):
            raise ValueError("inconsistent material removal")


def contract(items, values):
    """Independently authored sharp-edge endpoints and two inward directions."""
    from .language import gauges

    result = []
    for item in gauges(items, values):
        shape = item["shape"]
        if (
            set(item) != {"id", "shape"}
            or len(shape) != 14
            or shape[0] not in OPS
            or shape[1] < 0.001
        ):
            raise ValueError("invalid finish requirement")
        p, q, a, b = np.array(shape[2:], dtype=float).reshape(4, 3)
        length = dist(p, q)
        if (
            length < 0.001
            or abs(np.linalg.norm(a) - 1) > 1e-8
            or abs(np.linalg.norm(b) - 1) > 1e-8
            or abs(a @ b) > 1e-8
            or dist(np.cross(a, b), (q - p) / length) > 1e-8
        ):
            raise ValueError("expected orthonormal right-handed finish frame")
        rail = {
            "start_mm": p.tolist(),
            "end_mm": q.tolist(),
            "inward_u": a.tolist(),
            "inward_v": b.tolist(),
            "length_mm": length,
        }
        result.append(
            {"id": item["id"], "op": shape[0], "size_mm": shape[1], "rail": rail}
        )
    if not 1 <= len(result) <= 16:
        raise ValueError("expected 1..16 finish requirements")
    return result


def _boundary_matches(face, rail, r, rounded):
    m = gmsh.model
    p, a, b, t = _frame(rail)
    end = np.array(rail["end_mm"])
    boundary = m.getBoundary([face], oriented=False, combined=False)
    if len(boundary) != 4:
        return False
    # The two rails must land exactly on the supporting planes. Verify the
    # end profiles as well, not merely the area of an untrimmed support.
    expected = [
        (p + r * a, end + r * a, -b),
        (p + r * b, end + r * b, -a),
        (p + r * a, p + r * b, -t),
        (end + r * a, end + r * b, t),
    ]
    for index, (start, stop, normal) in enumerate(expected):
        for edge in boundary:
            ends = m.getBoundary([edge], oriented=False, combined=False)
            if len(ends) != 2:
                return False
            x, y = (m.getValue(*v, []) for v in ends)
            if (
                min(
                    max(dist(x, start), dist(y, stop)),
                    max(dist(x, stop), dist(y, start)),
                )
                > EPS
            ):
                continue
            arc = rounded and index >= 2
            if m.getType(*edge) != ("Circle" if arc else "Line"):
                return False
            if arc and not isclose(m.occ.getMass(*edge), r * pi / 2, abs_tol=EPS):
                return False
            other = [int(f) for f in m.getAdjacencies(*edge)[0] if f != face[1]]
            if (
                len(other) != 1
                or m.getType(2, other[0]) != "Plane"
                or dist(_normal(other[0]), normal) > EPS
            ):
                return False
            boundary.remove(edge)
            break
        else:
            return False
    return True


def _matching_faces(step, used=None):
    """Locate a unique quarter cylinder or 45 degree facet for each rail."""
    model = gmsh.model
    occ = model.occ
    rounded = step["op"] == "fillet"
    r = step["shape"][1]
    faces = [
        face
        for face in model.getEntities(2)
        if model.getType(*face) == ("Cylinder" if rounded else "Plane")
    ]
    if used is None:
        used = set()
    for rail in step["selected_edges"]:
        p, a, b, t = _frame(rail)
        length = rail["length_mm"]
        area = length * r * (pi / 2 if rounded else sqrt(2))
        center = p + t * length / 2 + (a + b) * r * ((1 - 2 / pi) if rounded else 0.5)
        matches = []
        for face in faces:
            if (
                not isclose(occ.getMass(*face), area, rel_tol=1e-7, abs_tol=1e-8)
                or dist(occ.getCenterOfMass(*face), center) > EPS
            ):
                continue
            if rounded:
                props = model.getEntityProperties(*face)[1]
                if (
                    abs(props[6] - r) > EPS
                    or np.linalg.norm(np.cross(props[3:6], t)) > EPS
                    or np.linalg.norm(np.cross(props[:3] - p - r * (a + b), t)) > EPS
                ):
                    continue
            elif dist(_normal(face[1]), -(a + b) / sqrt(2)) > EPS:
                continue
            if _boundary_matches(face, rail, r, rounded):
                matches.append(face)
        if len(matches) != 1 or matches[0] in used:
            raise FinishError("missing_or_ambiguous_finish_face")
        used.add(matches[0])
    return len(used)


def inspect(items):
    used = set()
    for item in items:
        try:
            _matching_faces(
                {
                    "op": item["op"],
                    "shape": ["edges", item["size_mm"]],
                    "selected_edges": [item["rail"]],
                },
                used,
            )
        except FinishError:
            return {"status": "fail", "unmatched": item["id"]}
    return {"status": "pass", "matched_faces": len(used)}


def _cutter(rail, r, rounded):
    """Reference boolean tool, independent of the edge finishing algorithms."""
    from ..sketch import extrude

    p, a, b, t = _frame(rail)
    length = rail["length_mm"]
    base = ["profile3d", *p, length, *t, *a]
    if not rounded:
        return extrude([*base, 3, 0, 0, r, 0, 0, r])
    square = extrude([*base, 4, 0, 0, r, 0, r, r, 0, r])
    occ = gmsh.model.occ
    circle = occ.addCylinder(*(p + r * (a + b)), *(t * length), r)
    cutter, _ = occ.cut(square, [(3, circle)])
    return cutter


def verify(path, steps, trace):
    """Compare reimported finish against independently cut stock, in both directions."""
    from ..program import build
    from .difference import _mass

    model = gmsh.model
    occ = model.occ
    step = trace[-1]
    rails = step["selected_edges"]
    size = step["shape"][1]
    matched = _matching_faces(step)
    expected = _volume(step["op"], size, rails)
    previous = model.getCurrent()
    model.add("finish_check")
    try:
        build(steps[:-1], [])
        stock = model.getEntities(3)
        original = _mass(stock)
        cutters = [
            piece
            for rail in rails
            for piece in _cutter(rail, size, step["op"] == "fillet")
        ]
        reference, _ = occ.cut(stock, cutters)
        actual = occ.importShapes(str(path), format="step")
        if len(reference) != 1 or len(actual) != 1:
            raise FinishError("invalid_finish_reference")
        removed = original - _mass(actual)
        if not isclose(removed, expected, rel_tol=1e-7, abs_tol=1e-7) or not isclose(
            original - _mass(reference), expected, rel_tol=1e-7, abs_tol=1e-7
        ):
            raise FinishError("finish_reference_volume")
        extra, _ = occ.cut(occ.copy(actual), occ.copy(reference))
        missing, _ = occ.cut(reference, actual)
        excess, loss = _mass(extra), _mass(missing)
        return {
            "status": "pass" if excess == loss == 0 else "fail",
            "matched_faces": matched,
            "expected_removed_mm3": expected,
            "removed_mm3": removed,
            "excess_mm3": excess,
            "missing_mm3": loss,
        }
    finally:
        model.remove()
        model.setCurrent(previous)
