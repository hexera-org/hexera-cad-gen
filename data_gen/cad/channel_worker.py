"""Inspect radial flow corridors without receiving a vane program."""

import math
import sys
from pathlib import Path

import gmsh

from ..inspect import import_step, occupancy
from . import attachment


def measure(path, count):
    if not 24 <= count <= 36:
        raise ValueError("unsupported channel count")
    gmsh.initialize(["cooling"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    import_step(path)
    (body,) = gmsh.model.getEntities(3)
    # Mid-pitch open corridors span the full entrance and exit, not just
    # test points at the mean radius. Use a small axial inset at each lip.
    result = []
    for i in range(count):
        angle = 360 * (i + 0.5) / count - 180
        a = math.radians(angle)
        gauge = [
            "rotbox",
            125 * math.cos(a),
            125 * math.sin(a),
            8.01,
            64,
            10,
            8.98,
            angle,
        ]
        _, capacity, forbidden = occupancy(
            body, gauge, void_bounds=[-160, -160, 0, 160, 160, 50]
        )
        result.append([capacity, forbidden])
    return {"sha256": attachment.digest(path.read_bytes()), "channels": result}


if __name__ == "__main__":
    root = Path("/work")
    (root / "channels.json").write_bytes(
        attachment.encode(measure(root / "disc.step", int(sys.argv[1])))
    )
