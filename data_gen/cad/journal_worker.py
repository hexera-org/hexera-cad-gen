"""Extract intact axial lands from each STEP body, without access to fit targets."""

import math
from pathlib import Path

import gmsh

from . import attachment, bores, fit_worker


def walls(body):
    model = gmsh.model
    result = []
    for face in model.getBoundary([body], combined=False, oriented=False):
        if model.getType(*face) != "Cylinder":
            continue
        data = bores.cylinder(face)
        land = bores.axial_wall(face, data, inward=data["inward"])
        if land is None:
            continue
        axis, ends = land
        rims = [point for point, _ in ends]
        area = model.occ.getMass(*face)
        length = rims[1][axis] - rims[0][axis]
        if length <= bores.EPS or not math.isclose(
            area, math.pi * data["diameter_mm"] * length, abs_tol=1e-8, rel_tol=1e-8
        ):
            continue
        result.append(
            {
                "axis": "xyz"[axis],
                "inward": bool(data["inward"]),
                "radius_mm": data["diameter_mm"] / 2,
                "rims_mm": rims,
                "area_mm2": area,
            }
        )
        if len(result) > 128:
            raise ValueError("too many journal candidates")
    return result


if __name__ == "__main__":
    root = Path("/work")
    hashes = [
        attachment.digest((root / f"{name}.step").read_bytes()) for name in ("a", "b")
    ]
    result = {
        "step_sha256": hashes,
        "walls": [walls(body) for body in fit_worker.open_pair(root)],
    }
    (root / "walls.json").write_bytes(attachment.encode(result))
