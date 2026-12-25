"""Re-import a bounded stack of STEP parts; check all pairs and export the stack."""

import math
import sys
from itertools import combinations
from pathlib import Path

import gmsh

from ..inspect import inertia_matches
from ..recheck import stable_step
from ..strict import key, loads
from . import attachment, fit_worker


def signature(bodies):
    occ = gmsh.model.occ
    rows = [
        [
            occ.getMass(*body),
            *occ.getCenterOfMass(*body),
            *occ.getMatrixOfInertia(*body),
        ]
        for body in bodies
    ]
    if not all(math.isfinite(v) for row in rows for v in row):
        raise ValueError("nonfinite product signature")
    return sorted(rows, key=lambda r: tuple(round(v, 6) for v in r[:4]))


def identify(bodies, signature_row, measured=None):
    """Recover a unique member after compound reimport, never by tag."""
    matches = []
    for body in bodies:
        row = measured[body] if measured is not None else signature([body])[0]
        if (
            math.isclose(row[0], signature_row[0], rel_tol=1e-7, abs_tol=1e-6)
            and math.dist(row[1:4], signature_row[1:4]) <= 1e-5
            and inertia_matches(
                {"inertia_mm5": row[4:]}, {"inertia_mm5": signature_row[4:]}
            )
        ):
            matches.append(body)
    if len(matches) != 1:
        raise ValueError("ambiguous assembly body")
    return matches[0]


def output_vertex(bodies, signature_row, point):
    member = identify(bodies, signature_row)
    vertices = set(gmsh.model.getBoundary([member], recursive=True, oriented=False))
    points = [gmsh.model.getValue(*v, []).tolist() for v in vertices if v[0] == 0]
    close = [p for p in points if math.dist(p, point) <= 1e-5]
    if len(close) != 1:
        raise ValueError("missing or ambiguous output vertex")
    return close[0]


def seat_area(lower, upper, z):
    """Intersect opposite planar face trims, never the untrimmed planes."""
    model = gmsh.model
    occ = model.occ

    def faces(body, sign):
        selected = []
        for face in model.getBoundary([body], combined=False, oriented=False):
            if model.getType(*face) != "Plane":
                continue
            box = model.getBoundingBox(*face)
            if max(abs(box[i] - z) for i in (2, 5)) > 1e-6:
                continue
            if sign * model.getNormal(face[1], [0, 0])[2] > 1 - 1e-9:
                selected.append(face)
        return selected

    a, b = faces(lower, 1), faces(upper, -1)
    if not a or not b:
        return 0
    common, _ = occ.intersect(occ.copy(a), occ.copy(b))
    if any(dim != 2 for dim, _ in common):
        raise ValueError("unresolved bearing face")
    area = math.fsum(occ.getMass(*face) for face in common)
    if common:
        occ.remove(common, recursive=True)
    return area


def local_seat(a, b, boxes, z):
    """Retry an indeterminate seat balance on a box enclosing ALL possible overlap.

    A coplanar annulus can split the hub face, changing OCC integration of
    distant cross-bores. Require empty full-solid intersections in both orders
    AND the original two volume balances within the padded common domain.
    """
    occ = gmsh.model.occ
    lo = [max(box[k] for box in boxes) - 0.1 for k in range(3)]
    hi = [min(box[k + 3] for box in boxes) + 0.1 for k in range(3)]
    if not lo[2] < z < hi[2] or any(l >= h for l, h in zip(lo, hi, strict=True)):
        raise ValueError("invalid seat domain")
    for first, second in ((a, b), (b, a)):
        common, _ = occ.intersect(occ.copy([first]), occ.copy([second]))
        if common:
            raise ValueError("nonempty seat intersection")
    clipped = []
    for body in (a, b):
        tool = (3, occ.addBox(*lo, *(h - l for h, l in zip(hi, lo, strict=True))))
        pieces, _ = occ.intersect(occ.copy([body]), [tool])
        if len(pieces) != 1 or pieces[0][0] != 3 or not occ.getMass(*pieces[0]) > 0:
            raise ValueError("unresolved local seat")
        clipped.append(pieces[0])
    local = fit_worker.measure(*clipped)
    if local["overlap_mm3"] != 0 or local["distance_mm"] > 1e-6:
        raise ValueError("unverified local seat")
    return {"overlap_mm3": 0.0, **fit_worker.separation(a, b)}


def check(root, request):
    gmsh.initialize(["product"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    occ = gmsh.model.occ
    parts = []
    for i, digest in enumerate(request["hashes"]):
        step = root / f"part{i}.step"
        if attachment.digest(step.read_bytes()) != digest:
            raise ValueError("changed product member")
        (body,) = occ.importShapes(str(step), format="step")
        if body[0] != 3 or body in parts or not occ.getMass(*body) > 0:
            raise ValueError("invalid product solid")
        parts.append(body)
    occ.synchronize()
    if len(gmsh.model.getEntities()) > 50000:
        raise ValueError("product too complex")
    before = signature(parts)
    if request.get("journals") or request.get("seats"):
        signatures = [signature([part])[0] for part in parts]
    if "output" in request:
        target = request["output"]
        selected = signature([parts[target["index"]]])[0]
    step = root / "assembly.step"
    gmsh.write(str(step))
    gmsh.clear()
    occ.importShapes(str(step), format="step")
    occ.synchronize()
    after = signature(gmsh.model.getEntities(3))
    for a, b in zip(before, after, strict=True):
        if (
            not math.isclose(a[0], b[0], rel_tol=1e-7, abs_tol=1e-6)
            or math.dist(a[1:4], b[1:4]) > 1e-5
            or not inertia_matches({"inertia_mm5": a[4:]}, {"inertia_mm5": b[4:]})
        ):
            raise ValueError("assembly roundtrip mismatch")
    output = {}
    contacts = {}
    if "seats" in request:
        measured = {body: signature([body])[0] for body in gmsh.model.getEntities(3)}
        ordered = [identify(measured, s, measured) for s in signatures]
        if len(set(ordered)) != len(parts):
            raise ValueError("ambiguous seated members")
        for spec in request["seats"]:
            i, j = spec["lower"], spec["upper"]
            contacts[tuple(sorted((i, j)))] = seat_area(
                ordered[i], ordered[j], spec["z_mm"]
            )
    if request.get("journals") or contacts:
        from . import journal_worker

        if not contacts:
            bodies = gmsh.model.getEntities(3)
            ordered = [identify(bodies, row) for row in signatures]
        if len(set(ordered)) != len(parts):
            raise ValueError("ambiguous journal members")
        output["walls"] = [journal_worker.walls(body) for body in ordered]
    if "output" in request:
        output["vertex_mm"] = output_vertex(
            gmsh.model.getEntities(3), selected, target["point_mm"]
        )
    # Reopen in source order: compound import does not promise tag order.
    gmsh.clear()
    bodies = []
    for i in range(len(parts)):
        (body,) = occ.importShapes(str(root / f"part{i}.step"), format="step")
        bodies.append(body)
    occ.synchronize()
    rows = []
    boxes = [gmsh.model.getBoundingBox(*body) for body in bodies] if contacts else []
    for i, j in combinations(range(len(bodies)), 2):
        a, b = bodies[i], bodies[j]
        # Strictly disjoint enclosing boxes prove zero common volume. Still
        # measure the STEP distance, and never shortcut a requested seat.
        if (
            boxes
            and (i, j) not in contacts
            and any(
                boxes[u][k + 3] + 1e-5 < boxes[v][k]
                for k in range(3)
                for u, v in ((i, j), (j, i))
            )
        ):
            result = {**fit_worker.separation(a, b), "overlap_mm3": 0.0}
        else:
            result = fit_worker.measure(a, b)
            if (
                (i, j) in contacts
                and result["overlap_mm3"] is None
                and result["witness"] is None
            ):
                spec = next(
                    s for s in request["seats"] if {s["upper"], s["lower"]} == {i, j}
                )
                result = local_seat(a, b, (boxes[i], boxes[j]), spec["z_mm"])
        row = {"indices": [i, j], **result}
        if (i, j) in contacts:
            row["area_mm2"] = contacts[i, j]
        rows.append(row)
    return {
        **output,
        "request_id": key(request),
        "signatures": after,
        "pairs": rows,
        "assembly_sha256": attachment.digest(stable_step(step.read_bytes())),
    }


if __name__ == "__main__":
    root = Path("/work")
    (root / "measurements.json").write_bytes(
        attachment.encode(check(root, loads(sys.argv[1])))
    )
