"""Dimension-free structure and continuous shape descriptors for retrieval."""

from collections import Counter
from itertools import groupby, pairwise

import numpy as np

from ..strict import key


def signature(facts):
    volume = facts["volume_mm3"]
    matrix = np.asarray(facts["inertia_mm5"]).reshape((3, 3))
    result = np.r_[
        facts["area_mm2"] / volume ** (2 / 3),
        np.linalg.eigvalsh(matrix) / volume ** (5 / 3),
    ]
    if not np.isfinite(result).all() or not (result > 0).all():
        raise ValueError("invalid shape signature")
    return result


def topology(graph):
    """Three rounds of face neighborhood refinement, invariant to tag order."""
    faces = graph["faces"]
    labels = [
        key(
            [
                f["surface"],
                f.get("cylinder", {}).get("inward"),
                sorted(map(len, f["loops"])),
            ]
        )
        for f in faces
    ]
    adjacent = [[] for _ in faces]
    for edge in graph["edges"]:
        i, j = edge["face_uses"]
        adjacent[i].append((edge["curve"], j))
        adjacent[j].append((edge["curve"], i))
    for _ in range(3):
        labels = [
            key([labels[i], sorted((curve, labels[j]) for curve, j in neighbors)])
            for i, neighbors in enumerate(adjacent)
        ]
    return key(sorted(labels))


def architecture(record):
    """Operation order, solved rule kinds and shared parameter incidence, not names."""
    nodes = record["construction_graph"]
    ops = record["operations"]
    features = record["source"]["program"]
    uses = {}
    sequence = []
    for i, (feature, node) in enumerate(zip(features, nodes, strict=True)):
        for parameter in node["parameters"]:
            uses.setdefault(parameter, []).append(i)
        sequence.append(
            [
                feature["op"],
                feature["shape"][0],
                "repeat" in feature,
                sorted(rule[0] for rule in feature.get("constraints", [])),
                sorted({ops[j]["shape"][0] for j in node["operations"]}),
            ]
        )
        if feature["shape"][0] in ("bezier", "bezier3d", "bezierturn"):
            start = 14 if feature["shape"][0] == "bezier3d" else 8
            codes = ops[node["operations"][0]]["shape"][start::3]
            chain = [c for c in codes if c]
            sequence[-1].append(min(chain[i:] + chain[:i] for i in range(len(chain))))
        if feature["op"] == "shell":
            data = ops[node["operations"][0]]["shell"]
            sequence[-1].append([len(data["outer"]), data["open_roles"]])
        if feature["shape"][0] == "nurbs":
            structure = []
            for j in node["operations"]:
                shape = ops[j]["shape"]
                degree, n, count = shape[10:13]
                multiplicities = [
                    len(list(group))
                    for _, group in groupby(shape[13 : 13 + n - degree])
                ]
                structure.append([degree, count, multiplicities])
            sequence[-1].append(structure)
        if feature["shape"][0] == "skin":
            structure = []
            for j in node["operations"]:
                shape = ops[j]["shape"]
                n, k = shape[10:12]
                codes = shape[12 : 12 + n]
                chain = [c for c in codes if c]
                structure.append(
                    [k, min(chain[i:] + chain[:i] for i in range(len(chain)))]
                )
            sequence[-1].append(structure)
        if feature["shape"][0] == "loft":
            sequence[-1].append(
                [
                    [ops[j]["shape"][10], len(ops[j]["loft"]["section_areas_mm2"])]
                    for j in node["operations"]
                ]
            )
        if feature["shape"][0] == "sweep":
            # No lengths, bend sizes or coordinates: distinguish routing
            # structure without counting dimensional siblings as new designs.
            routes = []
            for j in node["operations"]:
                op = ops[j]
                normals = [np.asarray(b["normal"]) for b in op["sweep"]["bends"]]
                turns = []
                for a, b in pairwise(normals):
                    dot = float(a @ b)
                    turns.append(
                        "same"
                        if dot > 1 - 1e-8
                        else "opposed"
                        if dot < -1 + 1e-8
                        else "spatial"
                    )
                routes.append([op["shape"][5] > 0, turns])
            sequence[-1].append(routes)
    return key([sequence, sorted(uses.values())])


def descriptors(record):
    graph = record["brep"]
    facts = record["measured_step"]
    kinds = graph["surface_counts"]
    handles = facts["shells"] - facts["boundary_euler"] // 2
    return {
        "topology": topology(graph),
        "architecture": architecture(record),
        "handles": handles,
        "cavities": facts["shells"] - 1,
        "curved": any(k != "Plane" for k in kinds),
        "surfaces": kinds,
        "operations": dict(Counter(op["op"] for op in record["operations"])),
    }
