"""Query both sides of the nominal take-up bracket on installed STEP members."""

import math
import sys
from pathlib import Path

import gmsh

from ..strict import key, loads
from . import attachment, thread, thread_scan_worker


def measure(folder, request):
    pair = thread.Pair(**request["dimensions"])
    path = folder / "assembly.step"
    raw = path.read_bytes()
    if attachment.digest(raw) != request["sha256"]:
        raise ValueError("unbound assembly")
    gmsh.initialize(["take-up"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    m = gmsh.model
    m.occ.importShapes(str(path), format="step")
    m.occ.synchronize()
    threaded = []
    for body in m.getEntities(3):
        faces = m.getBoundary([body], combined=False, oriented=False)
        if any(m.getType(*f) == "BSpline surface" for f in faces):
            threaded.append(body)
    if len(threaded) != 2 * len(request["origins"]):
        raise ValueError("wrong number of threaded members")
    stations = []
    spans = []
    for origin in request["origins"]:
        # The helical mass centroid is slightly eccentric, far less than
        # the station spacing. Verify the match by the complete helix scan.
        bodies = [
            b
            for b in threaded
            if math.dist(m.occ.getCenterOfMass(*b)[:2], origin[:2]) < 0.1
        ]
        bodies.sort(key=lambda b: m.occ.getCenterOfMass(*b)[2], reverse=True)
        for kind, body in zip(thread.MEMBERS, bodies, strict=True):
            threaded.remove(body)
            faces = thread_scan_worker.read_body(body, pair, kind, pair.pose(0), origin)
            spans.extend(f["spans"] for f in faces)
        row = {}
        for sign, probes in request["probes"].items():
            row[sign] = {}
            for name, points in probes.items():
                row[sign][name] = [
                    m.isInside(*body, [x + y for x, y in zip(origin, p, strict=True)])
                    for body, p in zip(bodies, points, strict=True)
                ]
        stations.append(row)
    if threaded or sorted(spans) != thread_scan_worker.knots(raw):
        raise ValueError("unmatched surfaces")
    return {"request_id": key(request), "stations": stations}


if __name__ == "__main__":
    root = Path("/work")
    (root / "contact.json").write_bytes(
        attachment.encode(measure(root, loads(sys.argv[1])))
    )
