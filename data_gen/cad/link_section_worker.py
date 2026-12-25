"""Batched transverse cuts of a straight prismatic STEP web in world coordinates."""

import math
import sys
from pathlib import Path

import gmsh
import numpy as np

from ..inspect import import_step
from ..strict import key, loads
from . import attachment


def section(body, center, axis, radius):
    m = gmsh.model
    occ = m.occ
    disk = occ.addDisk(*center, radius, radius, zAxis=axis)
    faces, _ = occ.intersect([(2, disk)], occ.copy([body]))
    try:
        if len(faces) != 1 or faces[0][0] != 2:
            raise ValueError("not a single web")
        face = faces[0]
        edges = occ.getCurveLoops(face[1])[1]
        if len(edges) != 1 or len(edges[0]) != 4:
            raise ValueError("expected rectangular slice")
        tensor = occ.getMatrixOfInertia(*face).reshape(3, 3)
        t = np.array([-axis[1], axis[0], 0])
        # Independent width from the extent of the cut, not its area.
        box = occ.getBoundingBox(*face)
        k = int(np.argmax(abs(t)))
        ends = sorted((box[j] - center[k]) / t[k] for j in (k, k + 3))
        return {
            "centroid_mm": list(occ.getCenterOfMass(*face)),
            "area_mm2": occ.getMass(*face),
            "iz_mm4": float(tensor[2, 2]),
            "it_mm4": float(t @ tensor @ t),
            "itz_mm4": float(t @ tensor[:, 2]),
            "extents_mm": list(map(float, ends)),
        }
    finally:
        if faces:
            occ.remove(faces, recursive=True)


def measure(root, request):
    gmsh.initialize(["link-sections"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    step = root / "member.step"
    if attachment.digest(step.read_bytes()) != request["sha256"]:
        raise ValueError("changed section source")
    facts = import_step(step)
    (body,) = gmsh.model.getEntities(3)
    bounds = facts["bounds"]
    result = []
    for point in request["centers_mm"]:
        radius = 1 + math.hypot(
            *(
                max(abs(bounds[i] - p), abs(bounds[i + 3] - p))
                for i, p in enumerate(point)
            )
        )
        result.append(section(body, point, request["axis"], radius))
    return {"request_id": key(request), "facts": facts, "slices": result}


if __name__ == "__main__":
    root = Path("/work")
    (root / "sections.json").write_bytes(
        attachment.encode(measure(root, loads(sys.argv[1])))
    )
