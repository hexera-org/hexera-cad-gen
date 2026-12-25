"""Replace a verified stack's smooth hardware in a separate assembly export."""

import sys
from pathlib import Path

import gmsh

from ..recheck import stable_step
from ..strict import key, loads
from . import attachment, product_worker, thread, thread_scan_worker


def match(rows):
    bodies = gmsh.model.getEntities(3)
    measured = {b: product_worker.signature([b])[0] for b in bodies}
    ordered = {
        name: product_worker.identify(bodies, s, measured) for name, s in rows.items()
    }
    if len(set(ordered.values())) != len(bodies) or len(ordered) != len(bodies):
        raise ValueError("ambiguous cartridge bodies")
    return ordered


def run(root, request):
    pair = thread.Pair(**request["dimensions"])
    m = gmsh.model
    gmsh.initialize(["installed-threads"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    occ = m.occ
    for name, digest in request["hashes"].items():
        if attachment.digest((root / (name + ".step")).read_bytes()) != digest:
            raise ValueError("changed assembly input")
    occ.importShapes(str(root / "source.step"), format="step")
    occ.synchronize()
    originals = match(request["signatures"])
    remove = [
        originals[f"{kind}_{i}"]
        for i in range(len(request["origins"]))
        for kind in thread.MEMBERS
    ]
    occ.remove(remove, recursive=True)
    keep = {name: body for name, body in originals.items() if body not in remove}
    for i, origin in enumerate(request["origins"]):
        for kind in thread.MEMBERS:
            (body,) = occ.importShapes(str(root / (kind + ".step")), format="step")
            occ.translate([body], *origin)
            keep[f"{kind}_{i}"] = body
    occ.synchronize()
    signatures = {k: product_worker.signature([b])[0] for k, b in keep.items()}
    path = root / "threaded.step"
    gmsh.write(str(path))
    raw = stable_step(path.read_bytes())
    path.write_bytes(raw)
    gmsh.clear()
    occ.importShapes(str(path), format="step")
    occ.synchronize()
    installed = match(signatures)
    stations = []
    for i, origin in enumerate(request["origins"]):
        bolt, nut = (installed[f"{kind}_{i}"] for kind in thread.MEMBERS)
        rows = {
            kind: thread_scan_worker.read_body(body, pair, kind, pair.pose(0), origin)
            for kind, body in [("bolt", bolt), ("nut", nut)]
        }
        rows["head_seat_mm2"] = product_worker.seat_area(
            installed[f"upper_{i}"], bolt, origin[2] + pair.length
        )
        rows["nut_seat_mm2"] = product_worker.seat_area(
            nut, installed[f"lower_{i}"], origin[2] + pair.projection + pair.nut
        )
        if request.get("check_interlock"):
            rows["controls"] = thread_scan_worker.controls([bolt, nut], pair, origin)
        stations.append(rows)
    if sorted(
        item["spans"]
        for station in stations
        for kind in thread.MEMBERS
        for item in station[kind]
    ) != thread_scan_worker.knots(raw):
        raise ValueError("unexpected installed surfaces")
    return {
        "request_id": key(request),
        "sha256": attachment.digest(raw),
        **({"signatures": signatures} if request.get("return_signatures") else {}),
        "solids": len(installed),
        "stations": stations,
    }


if __name__ == "__main__":
    root = Path("/work")
    (root / "installation.json").write_bytes(
        attachment.encode(run(root, loads(sys.argv[1])))
    )
