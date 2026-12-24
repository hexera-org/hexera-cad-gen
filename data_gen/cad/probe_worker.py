"""Independent STEP metrology and pose witnesses for supported probe-drive drawings."""

import math
import sys
from pathlib import Path

import gmsh

from ..inspect import support_bounds
from ..strict import key, loads
from . import attachment, crank_worker, fit_worker, journal_worker
from .difference import _mass


def facts(body):
    walls = journal_worker.walls(body)
    return {
        "volume_mm3": gmsh.model.occ.getMass(*body),
        "bounds_mm": support_bounds([body]),
        "walls": walls,
    }


def contact(first, second):
    occ = gmsh.model.occ
    gap = fit_worker.separation(first, second)
    amounts = []
    for a, b in ((first, second), (second, first)):
        common, _ = occ.intersect(occ.copy([a]), occ.copy([b]))
        amounts.append(_mass(common))
        if common:
            occ.remove(common, recursive=True)
    return {**gap, "common_mm3": amounts}


def sample(pair, kind, d, theta):
    occ = gmsh.model.occ
    x, y = d["e"] * math.cos(theta), d["e"] * math.sin(theta)
    first = crank_worker.place(pair[0], [0, 0, theta])
    if kind == "link":
        angle = math.atan2(-y, math.sqrt(d["L"] ** 2 - y**2))
        transform = [x, y, angle]
    else:
        transform = [x + d.get("R", 0), 0, 0]
    second = crank_worker.place(pair[1], transform)
    occ.synchronize()
    walls = journal_worker.walls(second)
    (output,) = [w for w in walls if w["inward"] and abs(w["radius_mm"] - 1.5) < 1e-6]
    row = {
        "angle_rad": theta,
        "output_mm": output["rims_mm"][0][:2],
        "pair": contact(first, second),
    }
    if kind == "yoke":
        roller = (3, occ.addCylinder(x, y, d["t"] + 1, 0, 0, d["u"], 1.5))
        row["roller"] = contact(roller, second)
        occ.remove([roller], recursive=True)
    if kind == "disk":
        occ.translate([second], 0.1, 0, 0)
        row["release"] = contact(first, second)
    occ.remove([first, second], recursive=True)
    return row


def measure(root, request):
    if [
        attachment.digest((root / f"{n}.step").read_bytes()) for n in ("a", "b")
    ] != request["step_sha256"]:
        raise ValueError("changed probe input")
    pair = fit_worker.open_pair(root)
    kind = request["kind"]
    if kind not in ("link", "disk", "yoke"):
        raise ValueError("unsupported mechanism")
    return {
        "request_id": key(request),
        "facts": [facts(body) for body in pair],
        "samples": [
            sample(pair, kind, request["drawing"], math.tau * i / 24) for i in range(24)
        ],
    }


if __name__ == "__main__":
    root = Path("/work")
    (root / "motion.json").write_bytes(
        attachment.encode(measure(root, loads(sys.argv[1])))
    )
