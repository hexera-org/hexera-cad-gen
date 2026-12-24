"""Isolated STEP metrology and independent rigid transforms for crank paths."""

import math
import sys
from pathlib import Path

import gmsh

from ..strict import key, loads
from . import attachment, crank, fit_worker, insertion, journal_worker


def metrology(body, fixture):
    box = list(gmsh.model.occ.getBoundingBox(*body))
    holes = []
    if not fixture:
        for wall in journal_worker.walls(body):
            if not wall["inward"] or wall["axis"] != "z":
                continue
            a, b = wall["rims_mm"]
            if (
                math.dist(a[:2], b[:2]) <= crank.EPS
                and abs(a[2] - box[2]) <= crank.EPS
                and abs(b[2] - box[5]) <= crank.EPS
            ):
                holes.append([*a[:2], wall["radius_mm"]])
    return {"bounds_mm": box, "bores": sorted(holes)}


def place(body, transform):
    occ = gmsh.model.occ
    x, y, angle = transform
    (copy,) = occ.copy([body])
    occ.rotate([copy], 0, 0, 0, 0, 0, 1, angle)
    occ.translate([copy], x, y, 0)
    a, b, c = occ.getCenterOfMass(*body)
    co, si = math.cos(angle), math.sin(angle)
    target = [x + a * co - b * si, y + a * si + b * co, c]
    if not math.dist(occ.getCenterOfMass(*copy), target) <= 1e-7 or not math.isclose(
        occ.getMass(*copy), occ.getMass(*body), rel_tol=1e-9
    ):
        raise ValueError("invalid link transform")
    return copy


def sweep(bodies, pair, metrics, bound, minimum):
    occ = gmsh.model.occ
    samples = []

    def probe(t):
        transforms = crank.pose(metrics, t)
        moved = [place(bodies[i], transforms[i]) for i in pair if i != 3]
        parts = moved + [bodies[3]] if pair[1] == 3 else moved
        row = None if t in (0, 1) else fit_worker.separation(*parts)
        if row is None or row["distance_mm"] <= minimum:
            occ.synchronize()
            row = fit_worker.measure(*parts)
        occ.remove(moved, recursive=True)
        samples.append({"fraction": t, "measurement": row})
        return row

    insertion.trace(bound, minimum, probe)
    return samples


def measure(folder, request):
    gmsh.initialize(["crank"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    occ = gmsh.model.occ
    bodies = []
    for name, digest in zip(crank.PARTS, request["step_sha256"], strict=True):
        path = folder / f"{name}.step"
        if attachment.digest(path.read_bytes()) != digest:
            raise ValueError("changed link geometry")
        (body,) = occ.importShapes(str(path), format="step")
        if body[0] != 3 or body in bodies or not occ.getMass(*body) > 0:
            raise ValueError("expected four distinct single solids")
        bodies.append(body)
    occ.synchronize()
    if len(gmsh.model.getEntities()) > 50000:
        raise ValueError("linkage too complex")
    parts = [metrology(b, i == 3) for i, b in enumerate(bodies)]
    rule = request["contract"]
    metrics = crank.assess(parts, rule)
    samples = []
    if metrics["status"] == "ready":
        minimum = rule["minimum_mm"]
        for pair, gap, bound in crank.paths(
            parts, metrics, minimum, tight=request.get("tight", False)
        ):
            samples.append(
                [] if gap is not None else sweep(bodies, pair, metrics, bound, minimum)
            )
    return {"request_id": key(request), "parts": parts, "samples": samples}


if __name__ == "__main__":
    root = Path("/work")
    (root / "paths.json").write_bytes(
        attachment.encode(measure(root, loads(sys.argv[1])))
    )
