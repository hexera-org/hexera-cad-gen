"""Isolated local sections from anonymous STEP, with common scaling for comparisons."""

import json
import math
import sys
from pathlib import Path

import gmsh
import numpy as np

from . import slices


def main(options, rotation=None):
    gmsh.initialize(["local"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    occ = gmsh.model.occ
    shapes = occ.importShapes("/work/input.step")
    if rotation is not None:
        occ.rotate(
            shapes,
            *rotation["pivot_mm"],
            *rotation["axis"],
            math.radians(rotation["angle_deg"]),
        )
    occ.synchronize()
    bodies = gmsh.model.getEntities(3)
    if not 1 <= len(bodies) <= 12 or len(gmsh.model.getEntities()) > 50000:
        raise ValueError("unsupported section geometry")
    masks = []
    for query in options:
        focus = np.array(query["focus_mm"])
        width = query["width_mm"]
        for i, axis in enumerate("xyz"):
            axes = slices.PLANES[axis]
            origin = focus[list(axes)] - width / 2
            material = np.zeros((slices.SIDE, slices.SIDE), dtype=bool)
            for body in bodies:
                faces = slices._cut(body, axis, focus[i], origin, width)
                try:
                    material |= slices._raster(faces, axes, origin, width / slices.SIDE)
                except ValueError as exc:
                    if str(exc) == "open raster contour":
                        return 2
                    raise
            masks.append(material[::-1])
    np.asarray(masks, dtype=np.uint8).tofile(Path("/work/sections.raw"))


if __name__ == "__main__":
    raise SystemExit(
        main(
            json.loads(sys.argv[1]),
            json.loads(sys.argv[2]) if len(sys.argv) > 2 else None,
        )
    )
