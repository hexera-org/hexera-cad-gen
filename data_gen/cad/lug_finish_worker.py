"""Finish two opposed pairs on verified assembly stock; never select by STEP tag."""

import math
import sys
from pathlib import Path

import gmsh

from ..recheck import stable_step
from ..strict import key, loads
from . import attachment, lug_finish, product_worker, thread_install_worker


def apply(body, points, z, size, rounded):
    m = gmsh.model
    occ = m.occ
    faces = m.getBoundary([body], combined=False, oriented=False)
    edges = [
        (e, f)
        for f in faces
        if m.getType(*f) == "Plane"
        for e in m.getBoundary([f], combined=False, oriented=False)
        if m.getType(*e) == "Circle"
    ]
    tags = []
    supports = []
    for xy in points:
        ((edge, face),) = [
            (e, f)
            for e, f in edges
            if math.dist(occ.getCenterOfMass(*e), [*xy, z]) < 1e-6
        ]
        tags.append(edge[1])
        supports.append(face[1])
    if rounded:
        (result,) = occ.fillet([body[1]], tags, [size])
    else:
        (result,) = occ.chamfer([body[1]], tags, supports, [size])
    occ.synchronize()
    return result


def resize(parts, points, radius, gap, delta):
    """Replace sharp projections and sockets on copies of the verified stock."""
    occ = gmsh.model.occ
    slab = (3, occ.addBox(-50, -50, -10, 100, 100, 10))
    (hub,), _ = occ.cut([parts["hub"]], [slab])
    plate = parts["plate"]
    for x, y in points:
        # Fill the blind pocket into surrounding stock before reboring.
        plug = (3, occ.addCylinder(x, y, -3.9, 0, 0, 3.9, radius + gap + 0.1))
        (plate,), _ = occ.fuse([plate], [plug])
        pocket = (3, occ.addCylinder(x, y, -3.8, 0, 0, 4, radius + gap - delta))
        (plate,), _ = occ.cut([plate], [pocket])
        lug = (3, occ.addCylinder(x, y, -3.4, 0, 0, 3.6, radius + delta))
        (hub,), _ = occ.fuse([hub], [lug])
    occ.synchronize()
    parts.update(hub=hub, plate=plate)


def build(root, request):
    source = root / "source.step"
    if attachment.digest(source.read_bytes()) != request["sha256"]:
        raise ValueError("changed machining stock")
    gmsh.initialize(["lug-finish"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    occ = gmsh.model.occ
    occ.importShapes(str(source), format="step")
    occ.synchronize()
    parts = thread_install_worker.match(request["signatures"])
    points = request["centers"]
    if "size_delta_mm" in request:
        resize(
            parts, points, request["radius"], request["gap"], request["size_delta_mm"]
        )
    for kind, z, f, c in (
        ("hub", -3.4, lug_finish.ROOT, lug_finish.TIP),
        ("plate", -3.8, lug_finish.FLOOR, lug_finish.MOUTH),
    ):
        hub = kind == "hub"
        body = apply(parts[kind], points, 0 if hub else z, f, True)
        parts[kind] = apply(body, points, z if hub else 0, c, False)
    sig = {k: product_worker.signature([body])[0] for k, body in parts.items()}
    out = root / "assembly.step"
    gmsh.write(str(out))
    raw = stable_step(out.read_bytes())
    out.write_bytes(raw)
    gmsh.clear()
    occ.importShapes(str(out), format="step")
    occ.synchronize()
    imported = thread_install_worker.match(sig)
    slab = (3, occ.addBox(-50, -50, -10, 100, 100, 10))
    lugs, _ = occ.intersect(occ.copy([imported["hub"]]), [slab])
    if len(lugs) != 2:
        raise ValueError("unexpected projections")
    return {
        "lug_volumes_mm3": [occ.getMass(*v) for v in lugs],
        "request_id": key(request),
        "signatures": sig,
        "sha256": attachment.digest(raw),
    }


if __name__ == "__main__":
    root = Path("/work")
    (root / "finish.json").write_bytes(
        attachment.encode(build(root, loads(sys.argv[1])))
    )
