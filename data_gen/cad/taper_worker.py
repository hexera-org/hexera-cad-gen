"""A quarantined, three-body seating study. Never edit installed hardware."""

import math
import sys
from pathlib import Path

import gmsh

from ..recheck import stable_step
from ..strict import key, loads
from . import attachment, product_worker, thread_install_worker
from . import coupling_worker as cw


def build(root, req):
    occ = gmsh.model.occ
    parts = {}
    for name, digest in req["sources"].items():
        src = root / (name + ".step")
        if attachment.digest(src.read_bytes()) != digest:
            raise ValueError("wrong reamer source")
        (parts[name],) = occ.importShapes(str(src), format="step")
    occ.synchronize()
    z = req["z_mm"]
    length = req["half_length_mm"]
    r = req["small_radius_mm"]
    slope = req["slope"]
    if (
        set(parts) != {"hub", "shaft"}
        or slope != 0.025
        or not (10 < length < 20 and 2 < r < 5 and 14 <= z <= 18)
    ):
        raise ValueError("unsupported reaming envelope")
    pin = (3, occ.addCone(-length, 0, z, 2 * length, 0, 0, r + 2 * length * slope, r))
    removed = {}
    for name, body in parts.items():
        initial = occ.getMass(*body)
        (parts[name],), _ = occ.cut([body], occ.copy([pin]))
        removed[name] = initial - occ.getMass(*body)
        if not removed[name] > 1e-4:
            raise ValueError("reaming removed no stock")
    parts["pin"] = pin
    occ.synchronize()
    signatures = {k: product_worker.signature([v])[0] for k, v in parts.items()}
    target = root / "taper.step"
    gmsh.write(str(target))
    raw = stable_step(target.read_bytes())
    target.write_bytes(raw)
    return {
        "request_id": key(req),
        "signatures": signatures,
        "sha256": attachment.digest(raw),
        "removed_mm3": removed,
    }


def inspect(root, req):
    path = root / "taper.step"
    if attachment.digest(path.read_bytes()) != req["sha256"]:
        raise ValueError("changed seating study")
    occ = gmsh.model.occ
    occ.importShapes(str(path), format="step")
    occ.synchronize()
    parts = thread_install_worker.match(req["signatures"])
    pin = parts["pin"]

    # Test an interior point independently of near-coincident Boolean cuts.
    # Rotate the pin sample into world space and query BOTH original solids.
    def witness(body, angle, station):
        x = station
        z = req["z_mm"]
        theta = math.radians(angle)
        r = req["small_radius_mm"] + req["slope"] * (req["half_length_mm"] - x)
        y = math.copysign(r - abs(x * math.sin(theta)) / 2, theta)
        local = [x, y, z]
        world = [
            x * math.cos(theta) - y * math.sin(theta),
            x * math.sin(theta) + y * math.cos(theta),
            z,
        ]
        return {
            "pin_local_mm": local,
            "world_mm": world,
            "inside_both": bool(
                gmsh.model.isInside(*pin, local) and gmsh.model.isInside(*body, world)
            ),
        }

    rows = {}
    for key_name in ("shaft", "hub"):
        body = parts[key_name]
        cones = [
            tag
            for _, tag in gmsh.model.getBoundary([body], oriented=False)
            if gmsh.model.getType(2, tag) == "Cone"
        ]
        if not cones:
            raise ValueError("missing seating surfaces")
        rows[key_name] = {
            "seated_mm3": cw.overlap(pin, body),
            "axial_poses": [
                {"dx_mm": dx, "overlap_mm3": cw.obstacle(pin, body, move=[dx, 0, 0])}
                for dx in (-40, -20, -10, -4, -2, -1, -0.25, 0.25)
            ],
            "twist": [
                {
                    "angle_deg": angle,
                    "overlap_mm3": cw.obstacle(pin, body, angle=angle),
                    "witness": witness(
                        body,
                        angle,
                        0.30 * req["half_length_mm"]
                        if key_name == "shaft"
                        else req["half_length_mm"] - 3,
                    ),
                }
                for angle in (-0.25, -0.05, 0.05, 0.25)
            ],
            "offsets": [
                {"dy_mm": dy, "overlap_mm3": cw.obstacle(pin, body, move=[0, dy, 0])}
                for dy in (-0.025, 0.025)
            ],
        }
    return {"request_id": key(req), "interfaces": rows}


if __name__ == "__main__":
    gmsh.initialize(["taper"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    root = Path("/work")
    request = loads(sys.argv[1])
    job = inspect if "signatures" in request else build
    (root / "taper.json").write_bytes(attachment.encode(job(root, request)))
