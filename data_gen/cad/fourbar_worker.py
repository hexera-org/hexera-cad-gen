"""Reopen the neutral installed solids and probe synchronized four-bar motion."""

import sys
from pathlib import Path

import gmsh

from ..strict import key, loads
from . import attachment, crank_worker, fit_worker, fourbar, insertion


def sweep(bodies, roles, metrics, pair, bound, minimum):
    occ = gmsh.model.occ
    samples = []
    lo, hi = metrics["limits_rad"]

    def probe(t):
        pose = fourbar.solve(metrics, lo + t * (hi - lo))
        moved = [
            crank_worker.place(bodies[n], fourbar.transform(metrics, roles[n], pose))
            for n in pair
        ]
        row = None if t in (0, 1) else fit_worker.separation(*moved)
        if row is None or row["distance_mm"] <= minimum:
            occ.synchronize()
            row = fit_worker.measure(*moved)
        occ.remove(moved, recursive=True)
        samples.append({"fraction": t, "measurement": row})
        return row

    insertion.trace(bound, minimum, probe)
    return samples


def measure(root, request):
    gmsh.initialize(["fourbar"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    occ = gmsh.model.occ
    bodies = {}
    for index, (name, digest) in enumerate(sorted(request["hashes"].items())):
        path = root / f"member{index}.step"
        if attachment.digest(path.read_bytes()) != digest:
            raise ValueError("changed four-bar member")
        (body,) = occ.importShapes(str(path), format="step")
        if body[0] != 3 or body in bodies.values() or not occ.getMass(*body) > 0:
            raise ValueError("invalid linkage solid")
        bodies[name] = body
    occ.synchronize()
    if len(gmsh.model.getEntities()) > 50000:
        raise ValueError("assembly too complex")
    metrics, groups, minimum = (request[k] for k in ("metrics", "groups", "minimum_mm"))
    roles = {n: g for g, names in groups.items() for n in names}
    samples = []
    for pair, gap, bound in fourbar.paths(metrics, groups, request["boxes"], minimum):
        samples.append(
            []
            if gap is not None
            else sweep(bodies, roles, metrics, pair, bound, minimum)
        )
    return {"request_id": key(request), "samples": samples}


if __name__ == "__main__":
    root = Path("/work")
    (root / "paths.json").write_bytes(
        attachment.encode(measure(root, loads(sys.argv[1])))
    )
