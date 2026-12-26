"""Generate independent through-bore fixtures, re-import STEP, gauge and section."""

import math
import sys
from pathlib import Path

import gmsh

from ..recheck import stable_step
from ..strict import key, loads
from . import assembly_scene_worker as scene
from . import attachment
from . import coupling_worker as cw

FAMILIES = ("block", "disk", "stepped", "slotted", "fork", "capsule", "boss", "ear")
DEFECTS = ("nominal", "missing", "blind", "displaced", "undersized", "web")


def build(family, defect):
    if family not in FAMILIES or defect not in DEFECTS:
        raise ValueError("unknown challenge")
    occ = gmsh.model.occ

    def box(*a):
        return (3, occ.addBox(*a))

    def cylinder(x, y, z, h, r):
        return (3, occ.addCylinder(x, y, z, 0, 0, h, r))

    def join(base, *parts):
        (body,), _ = occ.fuse([base], list(parts))
        return body

    def cut(base, tool):
        (body,), _ = occ.cut([base], [tool])
        return body

    radius = 1.6 + 0.1 * FAMILIES.index(family)
    stock = box(-9, -5, 0, 18, 10, 6) if family != "disk" else cylinder(0, 0, 0, 6, 7)
    if family == "stepped":
        stock = join(stock, box(-9, -5, 6, 4, 10, 3))
    elif family == "slotted":
        stock = cut(stock, box(5, -6, -1, 2, 8, 9))
    elif family == "fork":
        stock = cut(stock, box(-10, -2, -1, 6, 4, 8))
    elif family == "capsule":
        stock = join(stock, cylinder(-9, 0, 0, 6, 5), cylinder(9, 0, 0, 6, 5))
    elif family == "boss":
        stock = join(stock, cylinder(0, 0, 6, 3, 4))
    elif family == "ear":
        stock = join(stock, box(7, -3, 0, 6, 6, 4))
        stock = cut(stock, cylinder(10, 0, -1, 7, 1.4))
    if defect != "missing":
        x = radius + 0.5 if defect == "displaced" else 0
        r = radius * 0.7 if defect == "undersized" else radius
        stock = cut(stock, cylinder(x, 0, 1.3 if defect == "blind" else -1, 12, r))
        if defect == "web":
            stock = join(stock, cylinder(0, 0, 2, 0.7, r + 0.1))
    occ.synchronize()
    return stock, radius


def run(root, request):
    gmsh.initialize(["bore-benchmark"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    rows = []
    occ = gmsh.model.occ
    for family in FAMILIES:
        for defect in DEFECTS:
            gmsh.clear()
            body, r = build(family, defect)
            volume = occ.getMass(*body)
            path = root / f"{family}-{defect}.step"
            gmsh.write(str(path))
            raw = stable_step(path.read_bytes())
            path.write_bytes(raw)
            gmsh.clear()
            (body,) = occ.importShapes(str(path), format="step")
            occ.synchronize()
            if not math.isclose(volume, occ.getMass(*body), rel_tol=1e-7):
                raise ValueError("changed fixture")
            gauge = cw.gauge((0, 0, -1), (0, 0, 12), r - 0.1, {"stock": body})["stock"]
            rgb, _ = scene.section({"hub": body}, "y", [0, 0, 4], 30, ["hub"])
            rgb.tofile(path.with_suffix(".rgb"))
            rows.append(
                {
                    "family": family,
                    "mutation": defect,
                    "sha256": attachment.digest(raw),
                    "required_radius_mm": r,
                    "gauge": gauge,
                    "volume_mm3": volume,
                }
            )
    return {"request_id": key(request), "rows": rows}


if __name__ == "__main__":
    root = Path("/work")
    (root / "results.json").write_bytes(
        attachment.encode(run(root, loads(sys.argv[1])))
    )
