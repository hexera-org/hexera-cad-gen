"""Transform a single local STEP, then read back the installed solid in isolation."""

import math
import sys
from pathlib import Path

import gmsh

from ..inspect import import_step
from ..recheck import stable_step
from ..strict import key, loads
from . import attachment


def place(root, request):
    gmsh.initialize(["placement"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    source = root / "local.step"
    if attachment.digest(source.read_bytes()) != request["source"]:
        raise ValueError("changed local part")
    occ = gmsh.model.occ
    (body,) = occ.importShapes(str(source), format="step")
    if body[0] != 3:
        raise ValueError("expected local solid")
    for transform in request["transforms"]:
        if transform["angle_deg"]:
            occ.rotate(
                [body],
                *transform["pivot_mm"],
                *transform["axis"],
                math.radians(transform["angle_deg"]),
            )
        occ.translate([body], *transform["offset_mm"])
    occ.synchronize()
    output = root / "installed.step"
    gmsh.write(str(output))
    output.write_bytes(stable_step(output.read_bytes()))
    return {
        "request_id": key(request),
        "step_sha256": attachment.digest(output.read_bytes()),
        "facts": import_step(output),
    }


if __name__ == "__main__":
    root = Path("/work")
    (root / "placement.json").write_bytes(
        attachment.encode(place(root, loads(sys.argv[1])))
    )
