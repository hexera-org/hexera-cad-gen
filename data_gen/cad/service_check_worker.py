"""Reopen a service concept independently. Verify installation and disallowed motions."""

import math
import sys
from itertools import combinations
from pathlib import Path

import gmsh

from ..strict import key, loads
from . import attachment, fit_worker, thread_install_worker
from . import coupling_worker as cw


def inspect(root, req):
    path = root / "candidate.step"
    if attachment.digest(path.read_bytes()) != req["sha256"]:
        raise ValueError("unbound candidate")
    gmsh.initialize(["service-check"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    occ = gmsh.model.occ
    occ.importShapes(str(path), format="step")
    occ.synchronize()
    parts = thread_install_worker.match(req["signatures"])
    pin, rod, clip, shaft, hub = [
        parts[k] for k in ("pin", "keeper", "clip", "shaft", "hub")
    ]
    (hole,) = [f for f in cw.cylinders(pin) if f["axis"] == "y" and f["inner"]]
    x, z = hole["center"]
    diameter = min(
        f["diameter"] for f in cw.cylinders(pin) if f["axis"] == "x" and not f["inner"]
    )
    (bore,) = [f for f in cw.cylinders(shaft) if f["axis"] == "x" and f["inner"]]
    gap = (bore["diameter"] - diameter) / 2
    r = diameter / 2
    if not (
        0.034999 <= gap <= 0.060001
        and abs(hole["diameter"] - 1) < 1e-6
        and math.dist(bore["center"], [0, z]) < 1e-6
    ):
        raise ValueError("unexpected pin interface")
    # Measure the installed clip and groove independently from their circular walls.
    groove = min(c["diameter"] for c in cw.cylinders(rod) if not c["inner"])
    inner = min(c["diameter"] for c in cw.cylinders(clip) if c["inner"])
    if abs(groove - 0.56) > 1e-5 or abs(inner - 0.60) > 1e-5:
        raise ValueError("unexpected keeper groove")
    modified = {"pin", "keeper", "clip"}
    fixed = {k: v for k, v in parts.items() if k not in modified}
    # Axially disjoint bodies require no Boolean operation. Retain the proven bound.
    bounds = {k: gmsh.model.getBoundingBox(*v) for k, v in parts.items()}
    gaps = {}
    for a, b in combinations(parts, 2):
        if not {a, b} & modified:
            continue
        lo, hi = bounds[a], bounds[b]
        bound = max(max(lo[i] - hi[i + 3], hi[i] - lo[i + 3]) for i in range(3))
        if bound > 1e-6:
            gaps[a + ":" + b] = {"box_lower_mm": bound}
        else:
            gaps[a + ":" + b] = {
                **fit_worker.separation(parts[a], parts[b]),
                "overlap_mm3": cw.overlap(parts[a], parts[b]),
            }

    def gauge(start, vector, radius, targets):
        near = {
            k: v for k, v in targets.items() if bounds[k][5] >= start[2] - radius - 1e-5
        }
        return cw.gauge(start, vector, radius, near)

    y = r + 0.2
    # Entire seated-to-free swept envelopes. Clip spreading force remains unknown.
    # A cylindrical gauge would incorrectly extend the thin clip along Y.
    # Sweep the actual bounding rectangle from below its lowest edge to free space.
    box = (3, occ.addBox(x - 0.67, y + 0.03, z - 0.67, 1.34, 0.39, 51))
    clear = {
        k: {**fit_worker.separation(box, b), "overlap_mm3": cw.overlap(box, b)}
        for k, b in {**fixed, "pin": pin}.items()
        if bounds[k][5] >= z - 0.67
    }
    occ.remove([box], recursive=True)
    corridors = {
        "pin": gauge((-100, 0, z), (100 + bounds["pin"][3], 0, 0), r + 0.01, fixed),
        "head": gauge(
            (-100, 0, z),
            (100 - req["hub_mm"] / 2 - 0.25, 0, 0),
            req["head_mm"] / 2 + 0.01,
            fixed,
        ),
        "rod": gauge((x, -100, z), (0, 101 + y, 0), 0.41, {**fixed, "pin": pin}),
        "rod_head": gauge((x, -100, z), (0, 100 - y, 0), 0.65, {**fixed, "pin": pin}),
        "clip_envelope_excluding_rod": clear,
    }
    # The clip approaches along -Z with a slot facing down. A rigid clip must
    # resist withdrawal. No clearance credit for assumed elastic spreading.
    return {
        "request_id": key(req),
        "shaft_gap_mm": gap,
        "stem_mm": diameter,
        "center_mm": [x, z],
        "clip_groove_diameter_mm": groove,
        "clip_id_mm": inner,
        "modified_pairs": gaps,
        "corridors": corridors,
        "clip_rigid_exit_mm3": cw.obstacle(clip, rod, move=[0, 0, 0.38]),
        "rod_stops_mm3": [
            cw.obstacle(rod, pin, move=[0, 0.5, 0]),
            cw.obstacle(clip, pin, move=[0, -0.5, 0]),
        ],
        "walk_stops_mm3": [
            cw.obstacle(rod, hub, move=[-1.1, 0, 0]),
            cw.obstacle(pin, hub, move=[1.1, 0, 0]),
        ],
        "twist": [
            {"angle_deg": a, "overlap_mm3": cw.obstacle(shaft, pin, angle=a)}
            for a in (-1, -0.3, -0.25, 0, 0.25, 0.3, 1)
        ],
    }


if __name__ == "__main__":
    root = Path("/work")
    (root / "inspection.json").write_bytes(
        attachment.encode(inspect(root, loads(sys.argv[1])))
    )
