"""Independent region and intact axial wall evidence from one STEP member."""

import sys
from pathlib import Path

import gmsh

from ..inspect import import_step, occupancy
from ..strict import key, loads
from . import attachment, journal_worker


def measure(root, request):
    step = root / "member.step"
    if attachment.digest(step.read_bytes()) != request["sha256"]:
        raise ValueError("changed interface solid")
    gmsh.initialize(["interface"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    facts = import_step(step)
    (body,) = gmsh.model.getEntities(3)
    walls = journal_worker.walls(body)
    results = []
    for gauge in request["gauges"]:
        _, capacity, violation = occupancy(
            body, gauge["shape"], void_bounds=gauge.get("void_bounds")
        )
        results.append({"capacity_mm3": capacity, "violation_mm3": violation})
    return {
        "request_id": key(request),
        "walls": walls,
        "regions": results,
        "facts": facts,
    }


if __name__ == "__main__":
    root = Path("/work")
    (root / "interfaces.json").write_bytes(
        attachment.encode(measure(root, loads(sys.argv[1])))
    )
