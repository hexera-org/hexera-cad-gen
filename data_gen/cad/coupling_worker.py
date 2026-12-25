"""Measure the installed compound, gauge insertion corridors and force wrong motions."""

import math
import sys
from pathlib import Path

import gmsh

from ..strict import key, loads
from . import attachment, bores, fit_worker
from .difference import _mass


def cylinders(body):
    m = gmsh.model
    result = []
    for face in m.getBoundary([body], combined=False, oriented=False):
        if m.getType(*face) != "Cylinder":
            continue
        data = bores.cylinder(face)
        axis = max(range(3), key=lambda j: abs(data["axis"][j]))
        if abs(data["axis"][axis]) < 1 - 1e-10:
            raise ValueError("skew cylinder")
        center = [v for j, v in enumerate(data["axis_point_mm"]) if j != axis]
        result.append(
            {
                "axis": "xyz"[axis],
                "center": center,
                "inner": bool(data["inward"]),
                "diameter": data["diameter_mm"],
                "area": m.occ.getMass(*face),
            }
        )
    return result


def overlap(a, b):
    occ = gmsh.model.occ
    common, _ = occ.intersect(occ.copy([a]), occ.copy([b]))
    volume = _mass(common)
    if common:
        occ.remove(common, recursive=True)
    return volume


def obstacle(a, b, *, move=None, angle=None):
    occ = gmsh.model.occ
    copy = occ.copy([a])
    if angle is not None:
        occ.rotate(copy, 0, 0, 0, 0, 0, 1, math.radians(angle))
    else:
        occ.translate(copy, *move)
    volume = overlap(copy[0], b)
    occ.remove(copy, recursive=True)
    return volume


def gauge(origin, vector, radius, targets):
    occ = gmsh.model.occ
    tool = (3, occ.addCylinder(*origin, *vector, radius))
    result = {}
    for name, body in targets.items():
        result[name] = {
            "overlap_mm3": overlap(tool, body),
            **fit_worker.separation(tool, body),
        }
    occ.remove([tool], recursive=True)
    return result


def measure(root, request):
    gmsh.initialize(["cross-drive"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    occ = gmsh.model.occ
    path = root / "assembly.step"
    if attachment.digest(path.read_bytes()) != request["sha256"]:
        raise ValueError("unbound compound")
    bodies = occ.importShapes(str(path), format="step")
    occ.synchronize()
    if len(bodies) != 4 or len(gmsh.model.getEntities()) > 5000:
        raise ValueError("expected four installed members")
    parts = {}
    for name, volume in request["volumes"].items():
        (body,) = [
            b
            for b in bodies
            if b[0] == 3 and math.isclose(occ.getMass(*b), volume, rel_tol=1e-7)
        ]
        parts[name] = body
    if len(set(parts.values())) != 4:
        raise ValueError("ambiguous members")
    faces = {name: cylinders(body) for name, body in parts.items()}
    hub, shaft, pin, keeper = (parts[k] for k in ("hub", "shaft", "pin", "keeper"))
    d = request["dims"]
    z = d["height"] - d["end"]
    x = d["hub"] / 2 + d["wire"] / 2 + d.get("keeper_gap", 0.5)
    c = request["controls"]
    allowance = c["swept_gauge_allowance_mm"]
    # Oversized cylindrical envelopes cover the full sliding shanks, not
    # just a few poses. The pin head stays outside the barrel on entry.
    paths = {
        "shaft": gauge(
            (0, 0, -100), (0, 0, 200), d["shaft"] / 2 + allowance, {"hub": hub}
        ),
        "pin": gauge(
            (-100, 0, z),
            (200, 0, 0),
            d["pin"] / 2 + allowance,
            {"hub": hub, "shaft": shaft},
        ),
        "straight_wire": gauge(
            (x, -100, z),
            (0, 200, 0),
            d["wire"] / 2 + allowance,
            {"pin": pin, "hub": hub, "shaft": shaft},
        ),
    }
    controls = {}
    for direction in (-1, 1):
        angle = direction * c["shaft_rotation_deg"]
        shift = [0, 0, direction * c["shaft_pull_mm"]]
        slide = [direction * c["pin_walk_mm"], 0, 0]
        wire = [0, direction * c["keeper_walk_pin_diameters"] * d["pin"], 0]
        controls[str(direction)] = {
            "shaft_twist": obstacle(shaft, pin, angle=angle),
            "hub_twist": obstacle(hub, pin, angle=angle),
            "shaft_pull": obstacle(shaft, pin, move=shift),
            "hub_pull": obstacle(hub, pin, move=shift),
            "unlocked_twist": obstacle(shaft, hub, angle=angle),
            "unlocked_pull": obstacle(shaft, hub, move=shift),
            "head" if direction > 0 else "keeper": obstacle(
                pin if direction > 0 else keeper, hub, move=slide
            ),
            "wire_escape": obstacle(keeper, pin, move=wire),
        }
    return {
        "request_id": key(request),
        "cylinders": faces,
        "corridors": paths,
        "controls_mm3": controls,
    }


if __name__ == "__main__":
    folder = Path("/work")
    (folder / "audit.json").write_bytes(
        attachment.encode(measure(folder, loads(sys.argv[1])))
    )
