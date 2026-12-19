"""Extract a bounded face multigraph from one STEP in an isolated process."""

import math
import sys
from collections import defaultdict
from itertools import combinations
from pathlib import Path

import gmsh

from .inspect import import_step
from .run import write


def face_graph(path):
    facts = import_step(path)
    m = gmsh.model
    faces = m.getEntities(2)
    if not 1 <= len(faces) <= 256:
        raise ValueError("face count outside graph budget")
    nodes = []
    uses = defaultdict(list)
    for index, (dim, tag) in enumerate(faces):
        edges = m.getBoundary([(dim, tag)], combined=False, oriented=True)
        for _, edge in edges:
            uses[abs(edge)].append((index, 1 if edge > 0 else -1))
        nodes.append(
            {
                "surface": m.getType(dim, tag),
                "centroid_mm": list(m.occ.getCenterOfMass(dim, tag)),
                "area_mm2": m.occ.getMass(dim, tag),
                "edge_uses": len(edges),
            }
        )
    adjacent = set()
    incidence = []
    for edge, sides in sorted(uses.items()):
        if len(sides) != 2:
            raise ValueError("expected two oriented uses per boundary edge")
        (a, left), (b, right) = sides
        adjacent.add((a, b))
        incidence.append(
            {
                "faces": [a, b],
                "uses": [left, right],
                "curve": m.getType(1, edge),
                "length_mm": m.occ.getMass(1, edge),
            }
        )
    # Include all non-edge neighbors. No threshold selected using downstream mesh labels.
    proximity = []
    for i, j in combinations(range(len(faces)), 2):
        if (i, j) in adjacent:
            continue
        distance, *_ = m.occ.getDistance(*faces[i], *faces[j])
        if distance < 0 or not math.isfinite(distance):
            raise ValueError("unmeasured face distance")
        proximity.append({"faces": [i, j], "distance_mm": distance})
    return {
        "faces": nodes,
        "incidence": incidence,
        "proximity": proximity,
        "volume_mm3": facts["volume_mm3"],
        "bounds_mm": facts["bounds"],
    }


if __name__ == "__main__":
    gmsh.initialize([], readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        write(Path(sys.argv[2]), face_graph(Path(sys.argv[1])))
    finally:
        gmsh.finalize()
