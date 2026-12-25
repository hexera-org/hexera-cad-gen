"""Measure straight external socket corridors on an installed STEP compound."""

import sys
from pathlib import Path

import gmsh

from ..strict import key, loads
from . import attachment, coupling_worker, thread_install_worker


def measure(folder, request):
    path = folder / "assembly.step"
    if attachment.digest(path.read_bytes()) != request["sha256"]:
        raise ValueError("changed socket assembly")
    gmsh.initialize(["socket"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    occ = gmsh.model.occ
    occ.importShapes(str(path), format="step")
    occ.synchronize()
    parts = thread_install_worker.match(request["signatures"])
    boxes = {}
    if request.get("bound_threads"):
        boxes = {
            name: list(gmsh.model.getBoundingBox(*body))
            for name, body in parts.items()
            if name.startswith(("nut_", "bolt_"))
        }
    result = []
    for i, (x, y) in enumerate(request["centers"]):
        station = {}
        for side, z, dz in [
            ("upper", request["upper"], 80),
            ("lower", request["lower"], -80),
        ]:
            # Omit only the driven hardware at this station. All neighboring
            # hardware, the shaft and both sides of the flange remain present.
            targets = {
                k: b for k, b in parts.items() if k not in {f"bolt_{i}", f"nut_{i}"}
            }
            station[side] = coupling_worker.gauge(
                (x, y, z),
                (0, 0, dz),
                request["radius"],
                {k: b for k, b in targets.items() if k not in boxes},
            )
        result.append(station)
    return {
        "request_id": key(request),
        "stations": result,
        **({"thread_boxes": boxes} if boxes else {}),
    }


if __name__ == "__main__":
    root = Path("/work")
    (root / "access.json").write_bytes(
        attachment.encode(measure(root, loads(sys.argv[1])))
    )
