"""Toleranced through-bore metrology on the imported solid, never tool history."""

from math import dist, isclose, tau

import gmsh
import numpy as np

from ..inspect import openings_on_plane
from ..program import identifier, number, resolve
from .language import gauges

EPS = 1e-6


def contract(items, values, bounds, *, preview=False):
    if not items:
        raise ValueError("empty through-bore contract")
    ids = set()
    output = []
    for item in gauges(items, values, preview=preview):
        if set(item) != {"id", "shape", "center_tolerance_mm", "diameter_tolerance_mm"}:
            raise ValueError("expected bore ID, shape and tolerances")
        name = identifier(item["id"])
        axis, *dims = resolve(item["shape"], {})
        if name in ids or axis not in ("x", "y", "z"):
            raise ValueError("expected unique axial bores")
        ids.add(name)
        i = "xyz".index(axis)
        start = dims[:3]
        length, radius = dims[3:]
        if (
            abs(start[i] - bounds[i]) > EPS
            or abs(start[i] + length - bounds[i + 3]) > EPS
        ):
            raise ValueError("bore must span envelope planes")
        ct = number(item["center_tolerance_mm"])
        dt = number(item["diameter_tolerance_mm"])
        if not 0 <= dt < 2 * radius or not 0 <= ct < radius:
            raise ValueError("invalid bore tolerance")
        if any(
            not bounds[j] + radius < start[j] < bounds[j + 3] - radius
            for j in range(3)
            if j != i
        ):
            raise ValueError("bore outside stock")
        output.append({**item, "shape": [axis, *dims]})
    return output


def cylinder(face):
    """Determine radial orientation from the material boundary normal."""
    model = gmsh.model
    props = model.getEntityProperties(*face)[1]
    if len(props) != 7 or not np.isfinite(props).all() or props[6] <= 0:
        raise ValueError("invalid cylinder")
    axis = props[3:6]
    if abs(np.linalg.norm(axis) - 1) > EPS:
        raise ValueError("invalid axis")
    lo, hi = model.getParametrizationBounds(*face)
    uv = (lo + hi) / 2
    offset = model.getValue(*face, uv) - props[:3]
    radial = offset - axis * (axis @ offset)
    sign = float(model.getNormal(face[1], uv) @ radial / props[6])
    if not isclose(abs(sign), 1, abs_tol=EPS):
        raise ValueError("unknown boundary normal")
    return {
        "axis": axis.tolist(),
        "axis_point_mm": props[:3].tolist(),
        "diameter_mm": float(2 * props[6]),
        "inward": sign < 0,
    }


def axial_wall(face, data, *, inward=True):
    """Return complete cylindrical walls and adjacent planar supports, not tags in feedback."""
    m = gmsh.model
    occ = m.occ
    axis = np.array(data["axis"])
    i = int(np.argmax(abs(axis)))
    if data["inward"] != inward or np.linalg.norm(np.delete(axis, i)) > 1e-9:
        return None
    diameter = data["diameter_mm"]
    circumference = tau * diameter / 2
    rims = []
    for edge in set(m.getBoundary([face], combined=False, oriented=False)):
        neighbors = set(m.getAdjacencies(*edge)[0]) - {face[1]}
        if not neighbors and m.getType(*edge) == "Line":
            continue  # periodic seam
        if len(neighbors) != 1 or m.getType(*edge) != "Circle":
            return None
        cap = (2, int(next(iter(neighbors))))
        if m.getType(*cap) != "Plane" or not isclose(
            occ.getMass(*edge), circumference, abs_tol=EPS
        ):
            return None
        box = m.getBoundingBox(*cap)
        if box[i + 3] - box[i] > EPS:
            return None
        rims.append((list(occ.getCenterOfMass(*edge)), cap))
    if len(rims) != 2:
        return None
    rims.sort(key=lambda item: item[0][i])
    return i, rims


def _measure(face, data, bounds):
    wall = axial_wall(face, data)
    if wall is None:
        return None
    i, ends = wall
    rims = [point for point, _ in ends]
    end_planes = [bounds[i], bounds[i + 3]]
    diameter = data["diameter_mm"]
    circumference = tau * diameter / 2
    if any(
        abs(center[i] - z) > EPS for center, z in zip(rims, end_planes, strict=True)
    ):
        return None
    expected = circumference * (end_planes[1] - end_planes[0])
    if not isclose(gmsh.model.occ.getMass(*face), expected, rel_tol=1e-8, abs_tol=1e-8):
        return None
    return {"axis_index": i, "diameter_mm": diameter, "rims_mm": rims}


def inspect(items, bounds):
    """Reject extra openings, split/interrupted walls and ambiguous matches."""
    m = gmsh.model
    candidates = []
    for face in m.getEntities(2):
        if m.getType(*face) == "Cylinder":
            observed = _measure(face, cylinder(face), bounds)
            if observed is not None:
                candidates.append(observed)
    results = {}
    for axis in sorted({item["shape"][0] for item in items}):
        required = [item for item in items if item["shape"][0] == axis]
        i = "xyz".index(axis)
        actual = [c for c in candidates if c["axis_index"] == i]
        openings = [openings_on_plane(axis + side, bounds) for side in ("min", "max")]
        results["bore_count:" + axis] = {
            "status": "pass"
            if len(actual) == len(required) and openings == [len(required)] * 2
            else "fail",
            "required": len(required),
            "measured": len(actual),
            "openings": openings,
        }
        used = set()
        for item in required:
            _, x, y, z, _, radius = item["shape"]
            center = np.delete([x, y, z], i)
            matches = []
            nearest = None
            for j, c in enumerate(actual):
                position = max(
                    dist(center, np.delete(point, i)) for point in c["rims_mm"]
                )
                size = c["diameter_mm"] - 2 * radius
                if nearest is None or position < nearest["center_error_mm"]:
                    nearest = {
                        **c,
                        "center_error_mm": position,
                        "diameter_error_mm": size,
                    }
                if (
                    position <= item["center_tolerance_mm"] + EPS
                    and abs(size) <= item["diameter_tolerance_mm"] + EPS
                ):
                    matches.append((j, position, size))
            check = {"status": "fail", "matches": len(matches)}
            if nearest is not None and not matches:
                check["nearest"] = nearest
            if len(matches) == 1 and matches[0][0] not in used:
                j, position, size = matches[0]
                used.add(j)
                check.update(
                    status="pass",
                    **actual[j],
                    center_error_mm=position,
                    diameter_error_mm=size,
                )
            results["bore:" + item["id"]] = check
    return results
