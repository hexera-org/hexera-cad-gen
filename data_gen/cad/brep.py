"""Measure a STEP-local topology graph and sample possible feature attribution."""

from collections import Counter
from itertools import chain, product
from math import fsum, isclose

import gmsh
import numpy as np

from ..local import margin
from .bores import cylinder


def _samples(face):
    model = gmsh.model
    lo, hi = model.getParametrizationBounds(*face)
    samples = []
    coarse = product((0.5, 0.25, 0.75, 0.125, 0.875), repeat=2)
    # Narrow trims, especially annular faces, can exclude all coarse points.
    fine = (((i + 0.5) / 16, (j + 0.5) / 16) for i, j in product(range(16), repeat=2))
    for f in chain(coarse, fine):
        uv = lo + (hi - lo) * f
        point = model.getValue(*face, uv)
        if not np.isfinite(point).all() or not model.isInside(*face, point):
            continue
        normal = model.getNormal(face[1], uv)
        if isclose(float(np.linalg.norm(normal)), 1, abs_tol=1e-7):
            samples.append((point, normal))
        if len(samples) == 5:
            break
    return samples


def _attribute(samples, steps):
    # These are supporting tools, not authoritative ownership. Coplanar
    # merges can have more than one contributor. Never assign a nearest ID.
    if not samples:
        return {"samples": 0, "candidates": []}
    points, normals = map(np.asarray, zip(*samples, strict=True))
    offsets = normals * 1e-5
    candidates = []
    for i, step in enumerate(steps):
        shape = step["shape"]
        d = margin(points, shape)
        if not np.any(abs(d) < 1e-6):
            continue
        sign = 1 if step["op"] == "add" else -1
        hits = (
            (abs(d) < 1e-6)
            & (sign * margin(points - offsets, shape) > 1e-7)
            & (sign * margin(points + offsets, shape) < -1e-7)
        )
        if hits.any():
            candidates.append(
                {
                    "operation_index": step.get("operation_index", i),
                    "hits": int(hits.sum()),
                }
            )
    return {"samples": len(samples), "candidates": candidates}


def graph(facts, steps):
    m = gmsh.model
    entities = [m.getEntities(i) for i in range(3)]
    if sum(map(len, entities)) > 10000:
        raise ValueError("topology graph exceeds export limit")
    vertices, edges, faces = entities
    vertex_index = {tag: i for i, (_, tag) in enumerate(vertices)}
    edge_index = {tag: i for i, (_, tag) in enumerate(edges)}
    points = [m.getValue(*vertex, []).tolist() for vertex in vertices]
    curves = []
    for edge in edges:
        ends = m.getBoundary([edge], combined=False, oriented=False)
        curves.append(
            {
                "curve": m.getType(*edge),
                "length_mm": m.occ.getMass(*edge),
                "vertices": [vertex_index[tag] for _, tag in ends],
                "face_uses": [],
            }
        )
    surfaces = []
    for i, face in enumerate(faces):
        kind = m.getType(*face)
        _, wires = m.occ.getCurveLoops(face[1])
        loops = [[edge_index[abs(int(tag))] for tag in wire] for wire in wires]
        for loop in loops:
            for index in loop:
                curves[index]["face_uses"].append(i)
        samples = _samples(face)
        item = {
            "surface": kind,
            "area_mm2": m.occ.getMass(*face),
            "centroid_mm": m.occ.getCenterOfMass(*face),
            "loops": loops,
            "occ_bounds_mm": m.getBoundingBox(*face),
            "sampled_support": _attribute(samples, steps),
        }
        if samples:
            point, normal = samples[0]
            item.update(sample_mm=point.tolist(), normal=normal.tolist())
        if kind == "Cylinder":
            item["cylinder"] = cylinder(face)
        surfaces.append(item)
    if (
        len(faces) != facts["faces"]
        or not isclose(
            fsum(s["area_mm2"] for s in surfaces), facts["area_mm2"], rel_tol=1e-9
        )
        or any(len(c["face_uses"]) != 2 for c in curves)
    ):
        raise ValueError("inconsistent STEP graph")
    return {
        "vertices_mm": points,
        "edges": curves,
        "faces": surfaces,
        "surface_counts": dict(Counter(s["surface"] for s in surfaces)),
        "curve_counts": dict(Counter(c["curve"] for c in curves)),
        "faces_with_support": sum(
            bool(f["sampled_support"]["candidates"]) for f in surfaces
        ),
    }
