"""Reopen the seating study. Measure individual surfaces, not pin/shaft Booleans."""

import math
import sys
from pathlib import Path

import gmsh

from ..strict import key, loads
from . import attachment, thread_install_worker


def boundary(body):
    return gmsh.model.getBoundary([body], oriented=False)


def surfaces(body):
    result = {}
    for face in boundary(body):
        kind = gmsh.model.getType(*face)
        result.setdefault(kind, []).append(
            gmsh.model.getEntityProperties(*face)[1].tolist()
        )
    return result


def interior(body, xyz):
    m = gmsh.model
    point = m.occ.addPoint(*xyz)
    distances = [m.occ.getDistance(0, point, *f)[0] for f in boundary(body)]
    m.occ.remove([(0, point)])
    if not all(math.isfinite(x) and x >= 0 for x in distances):
        raise ValueError("invalid surface distance")
    return {
        "inside": bool(m.isInside(*body, xyz)),
        "boundary_distance_mm": min(distances),
    }


def run(root, req):
    path = root / "taper.step"
    if attachment.digest(path.read_bytes()) != req["sha256"]:
        raise ValueError("changed taper")
    gmsh.initialize(["taper-probe"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    occ = gmsh.model.occ
    occ.importShapes(str(path), format="step")
    occ.synchronize()
    parts = thread_install_worker.match(req["signatures"])
    pin, shaft = parts["pin"], parts["shaft"]
    result = {
        "request_id": key(req),
        "pin": surfaces(pin),
        "shaft": surfaces(shaft),
        "poses": [],
    }
    if len(req["points"]) != 4:
        raise ValueError("missing probe poses")
    for row in req["points"]:
        a = math.radians(row["angle_deg"])
        x, y, z = row["world_mm"]
        local = [
            x * math.cos(a) + y * math.sin(a),
            -x * math.sin(a) + y * math.cos(a),
            z,
        ]
        result["poses"].append(
            {
                "pin": interior(pin, local),
                "shaft": interior(shaft, [x, y, z]),
                "pin_local_mm": local,
            }
        )
    return result


if __name__ == "__main__":
    root = Path("/work")
    (root / "probe.json").write_bytes(attachment.encode(run(root, loads(sys.argv[1]))))
