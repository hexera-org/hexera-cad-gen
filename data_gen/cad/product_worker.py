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


def identify(bodies, signature_row):
    """Recover a unique member after compound reimport, never by tag."""
    matches = []
    for body in bodies:
        row = signature([body])[0]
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
    if request.get("journals"):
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
    if request.get("journals"):
        from . import journal_worker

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
    for i, j in combinations(range(len(bodies)), 2):
        a, b = bodies[i], bodies[j]
        rows.append({"indices": [i, j], **fit_worker.measure(a, b)})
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
