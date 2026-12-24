"""Sample rigid motions of one STEP solid in the isolated fit kernel."""

import math
import sys
from pathlib import Path

import gmsh

from ..strict import key, loads
from . import attachment, fit_worker, insertion


def measure(root, request):
    hashes = [
        attachment.digest((root / f"{name}.step").read_bytes()) for name in ("a", "b")
    ]
    if request["step_sha256"] != hashes:
        raise ValueError("changed input geometry")
    bodies = fit_worker.open_pair(root)
    index = request["moving"]
    plan = request["plan"]
    rotating = "start_deg" in plan
    start = plan if rotating else plan["start_mm"]
    minimum = request["minimum_mm"]
    occ = gmsh.model.occ
    original = bodies[index]
    if rotating:
        from ..inspect import support_bounds

        measured = insertion.sweep_bound(plan, support_bounds([original]))
        if measured["radius_bound_mm"] > plan["radius_bound_mm"] + 1e-7:
            raise ValueError("rotation radius inconsistent with imported solid")
    center = occ.getCenterOfMass(*original)
    volume = occ.getMass(*original)
    if not math.isfinite(volume) or volume <= 0 or not all(map(math.isfinite, center)):
        raise ValueError("invalid moving solid")
    samples = []

    def probe(t):
        pair = bodies.copy()
        if t != 1:
            # Always move a fresh copy: no accumulated transform error.
            (part,) = occ.copy([original])
            if rotating:
                pose = insertion.rotation_pose(plan, t)
                occ.rotate(
                    [part],
                    *pose["pivot_mm"],
                    *pose["axis"],
                    math.radians(pose["angle_deg"]),
                )
                expected = insertion.rotate_point(center, pose)
            else:
                shift = insertion.offset_at(start, t)
                occ.translate([part], *shift)
                expected = [a + b for a, b in zip(center, shift, strict=True)]
            error = math.dist(occ.getCenterOfMass(*part), expected)
            if (
                not math.isfinite(error)
                or error > 1e-7
                or not math.isclose(occ.getMass(*part), volume, rel_tol=1e-9)
            ):
                raise ValueError("invalid rigid motion")
            pair[index] = part
        row = None if t in (0, 1) else fit_worker.separation(*pair)
        if row is None or row["distance_mm"] <= max(1e-6, minimum):
            occ.synchronize()
            row = fit_worker.measure(*pair)
        if t != 1:
            occ.remove([part], recursive=True)
        samples.append({"fraction": t, "measurement": row})
        return row

    insertion.trace(start, minimum, probe)
    return {"request_id": key(request), "samples": samples}


if __name__ == "__main__":
    root = Path("/work")
    result = measure(root, loads(sys.argv[1]))
    (root / "path.json").write_bytes(attachment.encode(result))
