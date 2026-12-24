"""Isolated two-solid fit measurement in a shared mm frame."""

import json
import math
from itertools import chain
from pathlib import Path

import gmsh
import numpy as np

from .difference import _mass


def witness(a, b):
    """On Boolean failure prove a local clash only. Sampling cannot prove clearance."""
    m = gmsh.model
    occ = m.occ
    boxes = np.array([m.getBoundingBox(*body) for body in (a, b)])
    lo, hi = boxes[:, :3].max(axis=0), boxes[:, 3:].min(axis=0)
    width = float(min(hi - lo))
    # The old proportional size skipped any overlap box below 2.5 mm.
    # Keep the numerical floor, but allow that cube in a smaller box.
    h = max(0.005, width * 0.002)
    if not math.isfinite(width) or width <= 2 * h:
        return None
    # Try the center first: on curved surfaces the first inside grid point
    # can be too close to a boundary to contain the entire cube.
    for p in chain([(7, 7, 7)], np.ndindex(15, 15, 15)):
        center = lo + (hi - lo) * (np.array(p) + 0.5) / 15
        if not all(m.isInside(*body, center) for body in (a, b)):
            continue
        cube = [(3, occ.addBox(*(center - h), *[2 * h] * 3))]
        amount = _mass(cube)
        for body in (a, b):
            common, _ = occ.intersect(occ.copy(cube), occ.copy([body]))
            if not math.isclose(_mass(common), amount, rel_tol=1e-7, abs_tol=1e-12):
                break
        else:
            return {
                "witness_center_mm": center.tolist(),
                "witness_width_mm": 2 * h,
                "witness_mm3": amount,
            }
        # Keep the fallback bounded even for thousands of boundary samples.
        return None
    return None


def open_pair(root):
    gmsh.initialize(["fit"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    occ = gmsh.model.occ
    bodies = []
    for name in ("a", "b"):
        shapes = occ.importShapes(str(root / f"{name}.step"), format="step")
        if len(shapes) != 1 or shapes[0][0] != 3 or shapes[0] in bodies:
            raise ValueError("expected two separate solids")
        bodies.extend(shapes)
    occ.synchronize()
    if len(gmsh.model.getEntities()) > 50000:
        raise ValueError("assembly too large")
    return bodies


def separation(a, b):
    occ = gmsh.model.occ
    distance, *points = occ.getDistance(*a, *b)
    if not all(map(math.isfinite, (distance, *points))) or distance < 0:
        raise ValueError("invalid distance")
    return {"distance_mm": distance, "nearest_mm": [points[:3], points[3:]]}


def measure(a, b):
    occ = gmsh.model.occ
    gap = separation(a, b)
    try:
        intersection, _ = occ.intersect(occ.copy([a]), occ.copy([b]))
        overlap = _mass(intersection)
        for first, second in ((a, b), (b, a)):
            remainder, _ = occ.cut(occ.copy([first]), occ.copy([second]))
            if not math.isclose(
                _mass(remainder) + overlap, _mass([first]), abs_tol=1e-7, rel_tol=1e-9
            ):
                raise ValueError("inconsistent fit volumes")
    except Exception:  # noqa: BLE001 - kernel failure is never evidence of clearance
        proof = witness(a, b)
        return {"overlap_mm3": None, "distance_mm": None, "witness": proof}
    return {"overlap_mm3": overlap, **gap}


if __name__ == "__main__":
    root = Path("/work")
    (root / "fit.json").write_text(
        json.dumps(measure(*open_pair(root)), allow_nan=False)
    )
