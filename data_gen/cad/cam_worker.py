"""Isolated STEP annulus recognition and independent contact/release checks."""

import math
import sys
from pathlib import Path

import gmsh

from ..strict import loads
from . import attachment, cam, fit_worker, journal_worker


def annulus(body):
    model = gmsh.model
    faces = model.getBoundary([body], combined=False, oriented=False)
    if sorted(model.getType(*f) for f in faces) != [
        "Cylinder",
        "Cylinder",
        "Plane",
        "Plane",
    ]:
        return None
    walls = sorted(journal_worker.walls(body), key=lambda w: w["inward"])
    if [(w["axis"], w["inward"]) for w in walls] != [("z", False), ("z", True)]:
        return None
    outer, inner = walls
    for wall in walls:
        a, b = wall["rims_mm"]
        if math.dist(a[:2], b[:2]) > cam.EPS:
            return None
    if any(
        abs(a[2] - b[2]) > cam.EPS
        for a, b in zip(outer["rims_mm"], inner["rims_mm"], strict=True)
    ):
        return None
    return {
        "center_mm": outer["rims_mm"][0][:2],
        "bore_mm": inner["rims_mm"][0][:2],
        "z_mm": [p[2] for p in outer["rims_mm"]],
        "radius_mm": outer["radius_mm"],
        "bore_radius_mm": inner["radius_mm"],
        "volume_mm3": model.occ.getMass(*body),
    }


def _support(pair, bodies, pose):
    """Check opposite supports independently when tangent cuts lose volume balance."""
    occ = gmsh.model.occ
    # A failed volume partition can mask a nonempty common volume in the
    # generic fit result. Require empty intersections in both orders here.
    for a, b in (pair, pair[::-1]):
        common, _ = occ.intersect(occ.copy([a]), occ.copy([b]))
        if common:
            raise ValueError("nonempty common geometry at tangent pose")
    disk, roller = bodies
    nx, ny = pose["normal"]
    x = roller["center_mm"][0] - roller["radius_mm"] * nx
    y = roller["center_mm"][1] + pose["dy_mm"] - roller["radius_mm"] * ny
    extent = 3 * max(disk["radius_mm"], roller["radius_mm"]) + 1
    z0 = min(b["z_mm"][0] for b in bodies) - 1
    z1 = max(b["z_mm"][1] for b in bodies) + 1
    gaps = []
    for solid, side in zip(pair, (1, -1), strict=True):
        # Each slab covers the full transverse projection. Its near face is
        # 1 mm beyond the predicted contact plane, opposite the target body.
        slab = (
            3,
            occ.addBox(
                x + (1 if side == 1 else -2), y - extent, z0, 1, 2 * extent, z1 - z0
            ),
        )
        occ.rotate([slab], x, y, 0, 0, 0, 1, math.atan2(ny, nx))
        gaps.append(fit_worker.separation(solid, slab))
        occ.remove([slab], recursive=True)
    return {"contact_gap": fit_worker.separation(*pair), "slabs": gaps}


def measure(folder, rule):
    hashes = [
        attachment.digest((folder / f"{n}.step").read_bytes()) for n in ("a", "b")
    ]
    pair = fit_worker.open_pair(folder)
    bodies = [annulus(body) for body in pair]
    result = {"step_sha256": hashes, "bodies": bodies, "samples": []}
    if None in bodies:
        return result
    metrics = cam.assess(*bodies, rule)
    if metrics["failures"]:
        return result
    occ = gmsh.model.occ
    for pose in cam.poses(*bodies, metrics):
        first, second = occ.copy(pair)
        occ.rotate([first], *bodies[0]["bore_mm"], 0, 0, 0, 1, pose["angle_rad"])
        occ.translate([second], 0, pose["dy_mm"], 0)
        occ.synchronize()
        contact = fit_worker.measure(first, second)
        if contact.get("overlap_mm3") is None and contact.get("witness") is None:
            contact = _support((first, second), bodies, pose)
        nx, ny = pose["normal"]
        occ.translate([second], cam.RELEASE * nx, cam.RELEASE * ny, 0)
        occ.synchronize()
        release = fit_worker.measure(first, second)
        result["samples"].append({"pose": pose, "contact": contact, "release": release})
        occ.remove([first, second], recursive=True)
    return result


if __name__ == "__main__":
    root = Path("/work")
    (root / "contact.json").write_bytes(
        attachment.encode(measure(root, loads(sys.argv[1])))
    )
