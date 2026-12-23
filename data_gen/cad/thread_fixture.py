"""Sandbox-only helical ridge fixture. Illustrative dimensions, no standard thread claim."""

import math
import sys
from pathlib import Path

import gmsh


def create(kind):
    if kind not in ("shaft", "reversed", "smooth", "nut", "pin", "sleeve", "oversize"):
        raise ValueError("unknown fixture")
    gmsh.initialize(["thread"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    occ = gmsh.model.occ
    if kind in ("pin", "sleeve", "oversize"):
        if kind == "sleeve":
            solid, _ = occ.cut(
                [(3, occ.addCylinder(0, 0, 0, 0, 0, 10, 10))],
                [(3, occ.addCylinder(0, 0, -1, 0, 0, 12, 5))],
            )
        else:
            solid = [
                (3, occ.addCylinder(0, 0, -1, 0, 0, 12, 4.5 if kind == "pin" else 6))
            ]
    else:
        nut = kind == "nut"
        solid = [(3, occ.addCylinder(0, 0, -1, 0, 0, 14, 5.2 if nut else 5))]
        if kind != "smooth":
            # Sweep a triangular cross section around a three-turn helix by
            # interpolating wires. The nut cutter has radial and axial relief.
            wires = []
            for i in range(49):
                angle = math.tau * i / 16 * (-1 if kind == "reversed" else 1)
                z = 1.5 + 3 * i / 16
                h = 1.25 if nut else 0.9
                points = [
                    occ.addPoint(r * math.cos(angle), r * math.sin(angle), z + dz)
                    for r, dz in ((4.6, -h), (6.5 if nut else 6.1, 0), (4.6, h))
                ]
                edges = [occ.addLine(points[j - 1], points[j]) for j in range(3)]
                wires.append(occ.addWire(edges, checkClosed=True))
            ridge = occ.addThruSections(
                wires, makeSolid=True, makeRuled=False, maxDegree=5
            )
            solid, _ = occ.fuse(solid, ridge)
        if nut:
            solid, _ = occ.cut([(3, occ.addCylinder(0, 0, 2.5, 0, 0, 7, 10))], solid)
    if len(solid) != 1 or solid[0][0] != 3 or occ.getMass(*solid[0]) <= 0:
        raise ValueError("invalid fixture")
    occ.synchronize()
    gmsh.write(str(Path("/work/part.step")))


if __name__ == "__main__":
    create(sys.argv[1])
