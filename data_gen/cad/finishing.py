"""Geometric selection and verification for isolated right-angle rails."""

from math import dist, fsum, isclose, pi, sqrt

import gmsh
import numpy as np

from ..recheck import stable_step
from ..strict import key
from . import attachment

OPS = ("fillet", "chamfer", "inner_fillet")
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
    """Require a bijection of oriented supports and optional relative ranks."""
    if len(nominal) != len(current):
        return False
    used = set()
    for ref in nominal:
        matches = [
            i
            for i, rail in enumerate(current)
            if _parallel(ref, rail) and ref.get("peer_rank") == rail.get("peer_rank")
        ]
        if len(matches) != 1 or matches[0] in used:
            return False
        used.add(matches[0])
    return True


def _parallel(left, right):
    return left.get("concave", False) == right.get("concave", False) and all(
        dist(left[k], right[k]) <= 1e-7 for k in ("inward_u", "inward_v")
    )


def _rank(rail, options):
    """Order like-oriented peers along the local frame before midpoint filtering."""
    peers = [
        np.subtract(r["midpoint_mm"], rail["midpoint_mm"])
        for r, _, _ in options
        if _parallel(r, rail)
    ]
    _, a, b, t = _frame(rail)
    distances = np.asarray(peers) @ np.stack((a, b, t)).T
    return [
        len(peers),
        *(distances < -EPS).sum(axis=0).tolist(),
        *(distances > EPS).sum(axis=0).tolist(),
    ]


def _candidates(direction, near, within, concave):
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
        # The diagonal in both inward directions is solid for either kind.
        # A re-entrant corner has material on both transverse diagonals too.
        quadrants = [
            m.isInside(*body, middle + 1e-4 * offset)
            for offset in (a + b, a - b, b - a, -a - b)
        ]
        if quadrants != [1, int(concave), int(concave), 0]:
            continue
        row = {
            "start_mm": p.tolist(),
            "end_mm": q.tolist(),
            "midpoint_mm": middle.tolist(),
            "inward_u": a.tolist(),
            "inward_v": b.tolist(),
            "length_mm": length,
        }
        if concave:
            row["concave"] = True
        yield row, edge[1], int(faces[0])


def candidates(direction, near=None, within=None, *, concave=False):
    return sorted(
        _candidates(direction, near, within, concave),
        key=lambda item: item[0]["midpoint_mm"],
    )


def page(query):
    matches = candidates(
        query["direction"],
        query.get("near"),
        query.get("within"),
        concave=query.get("concave", False),
    )
    start = query.get("offset", 0)
    return {
        "total": len(matches),
        "offset": start,
        "edges": [r for r, _, _ in matches[start : start + 12]],
    }


def _frame(rail):
    p = np.array(rail["start_mm"])
    a, b = np.array(rail["inward_u"]), np.array(rail["inward_v"])
    if rail.get("concave"):
        # The patch lies in the void; reversing both axes preserves handedness.
        a, b = -a, -b
    return p, a, b, np.cross(a, b)


def _volume(op, r, rails):
    factor = 0.5 if op == "chamfer" else 1 - pi / 4
    return factor * r * r * fsum(row["length_mm"] for row in rails)


def apply(bodies, step, *, track_peers=False):
    if len(bodies) != 1:
        raise FinishError("expected_single_body")
    m = gmsh.model
    occ = m.occ
    occ.synchronize()
    shape = step["shape"]
    r, count = shape[1], shape[5]
    inner = step["op"] == "inner_fillet"
    options = candidates(shape[2:5], concave=inner)
    matches = [
        entry
        for entry in options
        if len(shape) == 6
        or dist(entry[0]["midpoint_mm"], shape[6:9]) <= shape[9] + EPS
    ]
    if len(matches) != count:
        raise FinishError("edge_count_mismatch", matched=len(matches), expected=count)
    rails, tags, faces = map(list, zip(*matches, strict=True))
    for i, rail in enumerate(rails):
        if track_peers or inner:
            rail["peer_rank"] = _rank(rail, options)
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
                if inner:
                    if m.isInside(*bodies[0], inside + r * offset):
                        raise FinishError("insufficient_corner_clearance", edge_index=i)
                    continue
                if not m.isInside(*bodies[0], inside + r * offset) or m.isInside(
                    *bodies[0], outside + r * offset
                ):
                    raise FinishError("insufficient_corner_stock", edge_index=i)
    before = occ.getMass(*bodies[0])
    try:
        if step["op"] != "chamfer":
            finished = occ.fillet([bodies[0][1]], tags, [r])
        else:
            finished = occ.chamfer([bodies[0][1]], tags, faces, [r])
    except Exception as exc:
        raise FinishError("kernel_finish_failed") from exc
    if (
        len(finished) != 1
        or finished[0][0] != 3
        or not isclose(
            (before - occ.getMass(*finished[0])) * (-1 if inner else 1),
            _volume(step["op"], r, rails),
            rel_tol=1e-7,
            abs_tol=1e-7,
        )
    ):
        raise FinishError("unexpected_finish_volume")
    return finished, rails


def tools(trace):
    """Expand every finish into signed analytical patches, retaining source indices."""
    result = []
    for index, step in enumerate(trace):
        if step["op"] == "shell":
            from .shell import plan

            data = plan(trace[0]["shape"], step["shape"])
            result.append(
                {"op": "cut", "shape": data["cavity"], "operation_index": index}
            )
            continue
        if step["op"] not in OPS:
            result.append(step)
            continue
        for rail in step["selected_edges"]:
            p, a, b, _ = _frame(rail)
            result.append(
                {
                    "op": "add" if step["op"] == "inner_fillet" else "cut",
                    "shape": [
                        "corner_chamfer"
                        if step["op"] == "chamfer"
                        else "corner_fillet",
                        *p.tolist(),
                        *a.tolist(),
                        *b.tolist(),
                        rail["length_mm"],
                        step["shape"][1],
                    ],
                    "operation_index": index,
                }
            )
    return result


def validate_evidence(step, record, evidence):
    shape = step["shape"]
    rails = record["selected_edges"]
    inner = step["op"] == "inner_fillet"
    amount = "added_mm3" if inner else "removed_mm3"
    opposite = "removed_mm3" if inner else "added_mm3"
    if (
        not isinstance(rails, list)
        or opposite in evidence
        or "expected_" + opposite in evidence
        or len(rails) != shape[5]
        or any(
            not isinstance(r, dict) or r.get("concave", False) is not inner
            for r in rails
        )
        or evidence["status"] != "pass"
        or type(evidence["matched_faces"]) is not int
        or evidence["matched_faces"] != len(rails)
        or evidence["excess_mm3"] != 0
        or evidence["missing_mm3"] != 0
    ):
        raise ValueError("invalid finish verification")
    expected = _volume(step["op"], shape[1], rails)
    for value in (
        record["delta_mm3"] if inner else -record["delta_mm3"],
        evidence["expected_" + amount],
        evidence[amount],
    ):
        if (
            type(value) not in (float, int)
            or not value > 0
            or not isclose(value, expected, rel_tol=1e-7, abs_tol=1e-7)
        ):
            raise ValueError("inconsistent finish volume")


def validate_sequence(steps, trace, report):
    """Validate all stages. Keep a single finish's original evidence layout."""
    indices = [i for i, step in enumerate(steps) if step["op"] in OPS]
    rows = [report] if len(indices) == 1 else report["stages"]
    if (
        not isinstance(rows, list)
        or len(rows) != len(indices)
        or report["status"] != "pass"
    ):
        raise ValueError("incomplete finish verification")
    for i, row in zip(indices, rows, strict=True):
        if len(indices) > 1 and (
            type(row["operation_index"]) is not int
            or row["operation_index"] != i
            or row["feature"] != steps[i]["id"]
        ):
            raise ValueError("misbound finish stage")
        validate_evidence(steps[i], trace[i], row)
        if (len(indices) > 1 or steps[i]["op"] == "inner_fillet") and any(
            "peer_rank" not in rail for rail in trace[i]["selected_edges"]
        ):
            raise ValueError("missing edge correspondence")
    if len(indices) > 1 and key(report) != key(_summary(rows)):
        raise ValueError("inconsistent finish totals")
    return rows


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
        if shape[0] == "inner_fillet":
            rail["concave"] = True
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
    inner = rail.get("concave", False)
    expected = [
        (p + r * a, end + r * a, b if inner else -b),
        (p + r * b, end + r * b, a if inner else -a),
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
                or (
                    dist(_normal(other[0]), normal) > EPS
                    and not (
                        inner and index >= 2 and dist(_normal(other[0]), -normal) <= EPS
                    )
                )
            ):
                return False
            boundary.remove(edge)
            break
        else:
            return False
    return True


def _matching_faces(step, used=None):
    """Locate a unique quarter cylinder or 45 degree facet for each rail."""
    from .bores import cylinder

    model = gmsh.model
    occ = model.occ
    rounded = step["op"] != "chamfer"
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
                    or cylinder(face)["inward"] != (step["op"] == "inner_fillet")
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


def _summary(rows):
    return {
        "status": "pass" if all(row["status"] == "pass" for row in rows) else "fail",
        "matched_faces": sum(row["matched_faces"] for row in rows),
        "removed_mm3": fsum(row.get("removed_mm3", 0) for row in rows),
        "added_mm3": fsum(row.get("added_mm3", 0) for row in rows),
        "stages": rows,
    }


def verify(path, steps, trace):
    """Compare every prefix to Boolean patches on independently built sharp stock."""
    from ..program import build
    from .difference import _mass

    model = gmsh.model
    occ = model.occ
    start = next(i for i, s in enumerate(steps) if s["op"] in OPS)
    stages = trace[start:]
    if not start or len(steps) != len(trace) or any(s["op"] not in OPS for s in stages):
        raise FinishError("invalid_finish_sequence")
    # A later feature may not consume a face, change its trim, or claim it twice.
    used = set()
    for step in stages:
        _matching_faces(step, used)
    previous = model.getCurrent()
    rows = []
    model.add("finish_check")
    try:
        build(steps[:start], [])
        reference = model.getEntities(3)
        for index, step in enumerate(stages, start):
            inner = step["op"] == "inner_fillet"
            size, rails = step["shape"][1], step["selected_edges"]
            expected = _volume(step["op"], size, rails)
            original = _mass(reference)
            patches = [
                piece
                for rail in rails
                for piece in _cutter(rail, size, step["op"] != "chamfer")
            ]
            reference, _ = (occ.fuse if inner else occ.cut)(reference, patches)
            final = index == len(steps) - 1
            artifact = path if final else prefix_path(path, index)
            actual = occ.importShapes(str(artifact), format="step")
            if len(reference) != 1 or len(actual) != 1:
                raise FinishError("invalid_finish_reference")
            sign = 1 if inner else -1
            measured = sign * (_mass(actual) - original)
            if any(
                not isclose(v, expected, rel_tol=1e-7, abs_tol=1e-7)
                for v in (measured, sign * (_mass(reference) - original))
            ):
                raise FinishError("finish_reference_volume")
            extra, _ = occ.cut(occ.copy(actual), occ.copy(reference))
            missing, _ = occ.cut(reference if final else occ.copy(reference), actual)
            excess, loss = _mass(extra), _mass(missing)
            amount = "added_mm3" if inner else "removed_mm3"
            row = {
                "status": "pass" if excess == loss == 0 else "fail",
                "matched_faces": len(rails),
                "expected_" + amount: expected,
                amount: measured,
                "excess_mm3": excess,
                "missing_mm3": loss,
            }
            if len(stages) > 1:
                row.update(
                    operation_index=index,
                    feature=step["id"],
                    step_sha256=_digest(artifact),
                )
            rows.append(row)
        return rows[0] if len(rows) == 1 else _summary(rows)
    finally:
        model.remove()
        model.setCurrent(previous)


def prefix_path(path, index):
    return path.with_name(f"{path.stem}-finish-{index}.step")


def _digest(path):
    if (
        path.is_symlink()
        or not path.is_file()
        or path.stat().st_size > attachment.LIMIT
    ):
        raise ValueError("invalid finish artifact")
    return attachment.digest(stable_step(path.read_bytes()))


def confirm_artifacts(directory, report):
    path = directory / "part.step"
    rows = report["stages"]
    if not isinstance(rows, list) or not 2 <= len(rows) <= 8:
        raise ValueError("invalid finish stages")
    for index, row in enumerate(rows):
        if (
            type(row["operation_index"]) is not int
            or not 1 <= row["operation_index"] <= 63
        ):
            raise ValueError("invalid finish artifact index")
        artifact = (
            path
            if index == len(rows) - 1
            else prefix_path(path, row["operation_index"])
        )
        if _digest(artifact) != row["step_sha256"]:
            raise ValueError("changed finish artifact")
