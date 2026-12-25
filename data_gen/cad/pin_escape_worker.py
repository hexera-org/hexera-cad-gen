"""Find installed plain cylindrical members with a free axial extraction corridor."""

import math
import sys
from pathlib import Path

import gmsh

from ..strict import key, loads
from . import attachment, journal_worker
from .coupling_worker import gauge


def measure(root, request):
    gmsh.initialize(["pin-escape"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    path = root / "assembly.step"
    if attachment.digest(path.read_bytes()) != request["sha256"]:
        raise ValueError("changed assembly")
    model = gmsh.model
    occ = model.occ
    bodies = occ.importShapes(str(path), format="step")
    occ.synchronize()
    if (
        not 2 <= len(bodies) <= 24
        or any(b[0] != 3 for b in bodies)
        or len(model.getEntities()) > 50000
    ):
        raise ValueError("expected 2..24 solids")
    boxes = [model.getBoundingBox(*b) for b in bodies]
    low = [min(b[i] for b in boxes) for i in range(3)]
    high = [max(b[i + 3] for b in boxes) for i in range(3)]
    candidates = []
    for j, body in enumerate(bodies):
        faces = model.getBoundary([body], combined=False, oriented=False)
        if len(faces) != 3 or sorted(model.getType(*f) for f in faces) != [
            "Cylinder",
            "Plane",
            "Plane",
        ]:
            continue
        walls = journal_worker.walls(body)
        if len(walls) != 1 or walls[0]["inward"]:
            continue
        wall = walls[0]
        i = "xyz".index(wall["axis"])
        a, b = wall["rims_mm"]
        r = wall["radius_mm"]
        length = b[i] - a[i]
        if not math.isclose(occ.getMass(*body), math.pi * r * r * length, rel_tol=1e-7):
            continue
        start = list(a)
        start[i] = low[i] - 1
        vector = [0, 0, 0]
        vector[i] = high[i] - low[i] + 2
        others = {str(k): v for k, v in enumerate(bodies) if k != j}
        candidates.append(
            {
                "index": j,
                "wall": wall,
                "start": start,
                "vector": vector,
                "pairs": gauge(start, vector, r + request["allowance_mm"], others),
            }
        )
    return {"request_id": key(request), "solids": len(bodies), "candidates": candidates}


if __name__ == "__main__":
    folder = Path("/work")
    (folder / "escape.json").write_bytes(
        attachment.encode(measure(folder, loads(sys.argv[1])))
    )
