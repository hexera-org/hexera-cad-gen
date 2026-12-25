"""DR02 installed access and backlash probes on a reimported threaded STEP."""

import sys
from pathlib import Path

import gmsh

from ..strict import key, loads
from . import attachment, fit_worker, thread_install_worker
from . import coupling_worker as cw


def annulus(x, y, z, dz, inner, outer, body):
    occ = gmsh.model.occ
    tools = [(3, occ.addCylinder(x, y, z, 0, 0, dz, r)) for r in (outer, inner)]
    (ring,), _ = occ.cut(tools[:1], tools[1:])
    value = cw.overlap(ring, body)
    occ.remove([ring], recursive=True)
    return value


def tools(body, xy, r, sign):
    """Bound a vertical 4 mm cutter orbit, including a 16 mm holder."""
    x, y = xy
    # sign +1 for approach from above the pocket; -1 below the boss.
    orbit = r - 2 * sign
    top = -3.8 if sign == 1 else 0
    rows = []
    for reach in (2, 12):
        z = top + sign * reach
        # The holder radius exceeds the orbit radius: its swept volume
        # is a full cylinder, including the central axis.
        row = cw.gauge((x, y, z), (0, 0, sign * 25), orbit + 8, {"part": body})["part"]
        rows.append({"reach_mm": reach, **row})
    # At full depth the R0.20 tool corner leaves only 1.80 mm of flat
    # cutting radius. The center stock at the floor is larger than at the wall.
    core = max(0, orbit - 2) if sign == 1 else 0
    result = {"holder": rows, "outer_orbit_core_radius_mm": core}
    if sign == 1:
        result["floor_core_radius_mm"] = max(0, orbit - 1.8)
        # A center pass overlaps the annular orbit if the leftover core
        # fits inside a radius-2 disk. Probe the full clearance cylinder.
        result["center"] = cw.gauge((x, y, -3.58), (0, 0, 12), 2, {"part": body})[
            "part"
        ]
    else:
        result["shank_mm3"] = annulus(x, y, -0.17, -12, r + 0.02, r + 4.02, body)
    return result


def measure(root, request):
    path = root / "assembly.step"
    if attachment.digest(path.read_bytes()) != request["sha256"]:
        raise ValueError("changed assembly")
    gmsh.initialize(["design-review"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    m = gmsh.model
    m.occ.importShapes(str(path), format="step")
    m.occ.synchronize()
    parts = thread_install_worker.match(request["signatures"])
    pin, shaft, keeper, hub = (parts[k] for k in ("pin", "shaft", "keeper", "hub"))
    shaft_faces = cw.cylinders(shaft)
    pin_faces = cw.cylinders(pin)
    (cross,) = [f for f in shaft_faces if f["axis"] == "x" and f["inner"]]
    (hole,) = [f for f in pin_faces if f["axis"] == "y" and f["inner"]]
    x, z = hole["center"]
    stem = min(f["diameter"] for f in pin_faces if f["axis"] == "x" and not f["inner"])
    (wire,) = [f for f in cw.cylinders(keeper) if f["axis"] == "y" and not f["inner"]]
    # The axial clearances are tested before fitting the wire. Include
    # bearing rings and heads whose Z ranges could cross the approach.
    targets = {k: b for k, b in parts.items() if k not in ("pin", "keeper")}

    # Use bounding boxes to discard vertically disjoint hardware first.
    excluded = {}

    def corridor(name, start, vector, radius, bodies):
        near = {
            k: b for k, b in bodies.items() if m.getBoundingBox(*b)[5] >= z - radius
        }
        excluded[name] = {
            k: z - radius - m.getBoundingBox(*b)[5]
            for k, b in bodies.items()
            if k not in near
        }
        return cw.gauge(start, vector, radius, near)

    shank = corridor(
        "shank",
        (-100, 0, z),
        (x + request["tail"] + 100, 0, 0),
        stem / 2 + 0.01,
        targets,
    )
    head = corridor(
        "head",
        (-100, 0, z),
        (100 - request["barrel"] / 2 - 0.25, 0, 0),
        request["head"] / 2 + 0.01,
        targets,
    )
    blank = corridor(
        "straight",
        (x, -100, z),
        (0, 200, 0),
        wire["diameter"] / 2 + 0.01,
        {**targets, "pin": pin},
    )
    formed = [
        cw.obstacle(keeper, pin, move=[0, sign * stem * 0.85, 0]) for sign in (-1, 1)
    ]
    twist = [
        {"angle_deg": a, "overlap_mm3": cw.obstacle(shaft, pin, angle=a)}
        for a in (-1, -0.30, 0, 0.30, 1)
    ]
    return {
        "request_id": key(request),
        "excluded_mm": excluded,
        "shaft": shaft_faces,
        "cross": cross,
        "pin": pin_faces,
        "wire": wire,
        "stem_mm": stem,
        "straight": blank,
        "head": head,
        "shank": shank,
        "formed_mm3": formed,
        "twist": twist,
        "keeper_hub": fit_worker.separation(keeper, hub),
        "mill": [
            {
                k: tools(parts[k], xy, request[k + "_radius"], sign)
                for k, sign in (("plate", 1), ("hub", -1))
            }
            for xy in request["centers"]
        ],
    }


if __name__ == "__main__":
    root = Path("/work")
    (root / "design.json").write_bytes(
        attachment.encode(measure(root, loads(sys.argv[1])))
    )
