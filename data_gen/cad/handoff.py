"""Nominal, family-specific geometry evidence from reimported STEP only."""

import json
from math import dist, isclose, pi
from pathlib import Path

import gmsh

from ..inspect import import_step
from ..strict import loads
from . import sections


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def close(a, b):
    return isclose(a, b, abs_tol=1e-6, rel_tol=0)


def passage():
    model = gmsh.model
    occ = model.occ
    ports = {}
    material = model.getEntities(3)
    caps = []
    for name, center, normal, r in (
        ("x_min", [0, 12, 10], [-1, 0, 0], 4),
        ("x_max", [48, 12, 10], [1, 0, 0], 4),
        ("z_max", [24, 12, 30], [0, 0, 1], 3),
    ):
        matches = []
        for edge in model.getEntities(1):
            if model.getType(*edge) != "Circle":
                continue
            c = occ.getCenterOfMass(*edge)
            radius = occ.getMass(*edge) / (2 * pi)
            box = model.getBoundingBox(*edge)
            axis = next(i for i, v in enumerate(normal) if v)
            if (
                dist(c, center) < 1e-6
                and close(radius, r)
                and close(box[axis], box[axis + 3])
            ):
                matches.append((c, radius))
        require(len(matches) == 1, "port_rim")
        c, radius = matches[0]
        ports[name] = {
            "center_mm": c,
            "diameter_mm": 2 * radius,
            "outward_axis": normal,
        }
        # Temporary plugs are outside the part; never modify the exported STEP.
        caps.append((3, occ.addCylinder(*center, *normal, r)))
    box = occ.addBox(-5, -5, -5, 58, 34, 40)
    voids, _ = occ.cut([(3, box)], material + caps)
    occ.synchronize()
    require(len(voids) == 2 and all(d == 3 for d, _ in voids), "void_count")
    inside = [body for body in voids if not model.isInside(*body, [-3, -3, -3])]
    require(len(inside) == 1, "outside_not_separated")
    body = inside[0]
    for port in ports.values():
        witness = [
            a - b for a, b in zip(port["center_mm"], port["outward_axis"], strict=True)
        ]
        require(model.isInside(*body, witness) == 1, "disconnected_port")
    return {
        "profile": "three_port_passage",
        "ports": ports,
        "connected_void_mm3": occ.getMass(*body),
    }


def walls(name):
    family, length, d = sections.CONFIGS[name]
    w, h, t = d["width"], d["height"], d["wall"]
    model = gmsh.model
    pairs = {}
    (solid,) = model.getEntities(3)
    require(
        bool(model.isInside(*solid, [length / 2, w - t / 2, h / 2]))
        == (family == "tube"),
        "section_closure",
    )
    for label, axis, outer, inner in (
        ("bottom", 2, 0, t),
        ("top", 2, h, h - t),
        ("web", 1, 0, t),
        ("return", 1, w, w - t),
    ):
        if label == "return" and family == "channel":
            continue
        offsets = []
        for target in (outer, inner):
            found = []
            for face in model.getEntities(2):
                box = model.getBoundingBox(*face)
                if model.getType(*face) != "Plane" or not close(
                    box[axis], box[axis + 3]
                ):
                    continue
                offset = model.occ.getCenterOfMass(*face)[axis]
                if not close(offset, target):
                    continue
                for x in (length / 4, length / 2, 3 * length / 4):
                    point = [x, w / 2, h / 2]
                    point[axis] = offset
                    require(model.isInside(*face, point) == 1, "missing_wall_patch")
                found.append(offset)
            require(len(found) == 1, "wall_face")
            offsets.append(found[0])
        thickness = abs(offsets[1] - offsets[0])
        require(close(thickness, t), "wall_thickness")
        pairs[label] = {
            "axis": "xyz"[axis],
            "outer_mm": offsets[0],
            "inner_mm": offsets[1],
            "midplane_mm": sum(offsets) / 2,
            "thickness_mm": thickness,
        }
    return {"profile": "paired_planar_walls", "walls": pairs}


def inspect(path, name):
    facts = import_step(path)
    require(
        facts["solids"] == facts["shells"] == 1
        and not facts["edge_incidence_errors"]
        and not facts["loose_entities"],
        "invalid_solid",
    )
    if name == "manifold":
        return passage()
    require(
        name in sections.CONFIGS and sections.CONFIGS[name][0] in ("channel", "tube"),
        "unsupported_profile",
    )
    return walls(name)


if __name__ == "__main__":
    root = Path("/work")
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    try:
        try:
            result = inspect(
                root / "model.step", loads((root / "job.json").read_bytes())["brief"]
            )
        except ValueError as exc:
            result = {"rejected": str(exc)}
        (root / "result.json").write_text(json.dumps(result, allow_nan=False))
    finally:
        gmsh.finalize()
