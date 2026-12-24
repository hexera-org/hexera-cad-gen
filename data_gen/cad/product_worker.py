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
