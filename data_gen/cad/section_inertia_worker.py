"""Measure a transverse slice of an imported link without its design program."""

import math
import sys
from pathlib import Path

import gmsh

from ..inspect import import_step
from ..strict import key, loads
from . import attachment


def measure(root, request):
    path = root / "link.step"
    if attachment.digest(path.read_bytes()) != request["sha256"]:
        raise ValueError("unbound section geometry")
    gmsh.initialize(["link"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    facts = import_step(path)
    (body,) = gmsh.model.getEntities(3)
    occ = gmsh.model.occ
    direction = request["normal"]
    center = request["center_mm"]
    bounds = facts["bounds"]
    radius = 1 + math.hypot(
        *(
            max(abs(bounds[i] - center[i]), abs(bounds[i + 3] - center[i]))
            for i in range(3)
        )
    )
    disk = occ.addDisk(*center, radius, radius, zAxis=direction)
    sections, _ = occ.intersect([(2, disk)], occ.copy([body]))
    if len(sections) != 1 or sections[0][0] != 2:
        raise ValueError("expected one section")
    face = sections[0]
    return {
        "request_id": key(request),
        "area_mm2": occ.getMass(*face),
        "centroid_mm": occ.getCenterOfMass(*face),
        "in_plane_bending_i_mm4": float(occ.getMatrixOfInertia(*face)[8]),
    }


if __name__ == "__main__":
    root = Path("/work")
    (root / "section.json").write_bytes(
        attachment.encode(measure(root, loads(sys.argv[1])))
    )
