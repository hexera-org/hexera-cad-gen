"""Sandbox entry point: construct, measure, export, clear, inspect again."""

import json
import math
import os
from pathlib import Path

import gmsh
import numpy as np

from .. import inspect, program
from ..strict import loads
from . import walls
from .catalog import CATALOG, design


def require(test, code):
    if not test:
        raise ValueError(code)


def close(a, b):
    return np.allclose(a, b, rtol=1e-8, atol=1e-6)


def resolve(regions):
    """Match trimmed analytic faces, without assuming stable enumeration."""
    model = gmsh.model
    faces = []
    for face in model.getEntities(2):
        kind = model.getType(*face)
        box = np.array(model.getBoundingBox(*face))
        spans = box[3:] - box[:3]
        faces.append(
            (kind, model.occ.getCenterOfMass(*face), model.occ.getMass(*face), spans)
        )
    result = {}
    used = set()
    for region in regions:
        axis = "xyz".index(region["axis"])
        matches = []
        for index, (kind, center, area, spans) in enumerate(faces):
            if (
                kind != region["type"]
                or not close(center, region["center_mm"])
                or not close(area, region["area_mm2"])
            ):
                continue
            if kind == "Plane":
                if spans[axis] > 1e-6:
                    continue
            else:
                r = region["radius_mm"]
                if not close(np.delete(spans, axis), 2 * r) or not close(
                    spans[axis], area / (math.tau * r)
                ):
                    continue
            matches.append(index)
        require(len(matches) == 1 and matches[0] not in used, "interface_mismatch")
        used.update(matches)
        kind, center, area, spans = faces[matches[0]]
        result[region["id"]] = {
            "type": kind,
            "center_mm": center,
            "area_mm2": area,
            "extent_mm": spans.tolist(),
        }
    require(len(result) == len(regions), "duplicate_region")
    return result


def preview():
    edges = []
    for edge in gmsh.model.getEntities(1):
        lo, hi = gmsh.model.getParametrizationBounds(*edge)
        u = np.linspace(lo[0], hi[0], 65 if gmsh.model.getType(*edge) != "Line" else 2)
        edges.append(gmsh.model.getValue(*edge, u).reshape(-1, 3))
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 640">',
        '<rect width="800" height="640" fill="#f5f8fb"/>',
    ]
    for i, (name, x, y) in enumerate(
        [
            ("Isometric", [1, -1, 0], [-1, -1, -2]),
            ("Top", [1, 0, 0], [0, -1, 0]),
            ("Front", [1, 0, 0], [0, 0, -1]),
            ("Right", [0, 1, 0], [0, 0, -1]),
        ]
    ):
        axes = np.array([x, y], float)
        lines = [
            edge @ (axes / np.linalg.norm(axes, axis=1)[:, None]).T for edge in edges
        ]
        points = np.vstack(lines)
        center = (points.max(axis=0) + points.min(axis=0)) / 2
        scale = min([352, 248] / np.ptp(points, axis=0))
        svg.append(
            f'<g transform="translate({200 + 400 * (i % 2)} {146 + 320 * (i // 2)})"><text y="150" text-anchor="middle" font-family="sans-serif" fill="#14506a">{name}</text>'
        )
        for line in lines:
            coords = " ".join(f"{a:.2f},{b:.2f}" for a, b in (line - center) * scale)
            svg.append(
                f'<polyline fill="none" stroke="#174967" stroke-width="1.35" points="{coords}"/>'
            )
        svg.append("</g>")
    Path("views.svg").write_text("\n".join([*svg, "</svg>"]))


def measure(family, p, nominal):
    tree, regions, volume, rules = design(family, p)
    steps = [{k: v for k, v in item.items() if k != "depends_on"} for item in tree]
    gmsh.clear()
    gmsh.model.add("component")
    history = []
    program.build(program.compile_steps(steps, {}), history)
    require(
        all(f["effective"] and f["solids"] == 1 for f in history), "ineffective_feature"
    )
    native = inspect.shape_facts()
    resolve(regions)
    path = "model.step" if nominal else "challenge.step"
    gmsh.write(path)
    imported = inspect.import_step(path)
    measured = resolve(regions)
    wall = walls.screen()
    require(wall["status"] == "pass", "wall_screen")
    rules["wall_screen"] = wall
    if family == "housing":
        from .housing import check

        rules.update(check(p, measured))
    if family == "clevis":
        left, right = (
            measured[f"pivot:{side}_pin_bearing"] for side in ("left", "right")
        )
        gap = (
            right["center_mm"][0]
            - left["center_mm"][0]
            - (right["extent_mm"][0] + left["extent_mm"][0]) / 2
        )
        require(close(gap, p["gap"]), "tongue_clearance")
        rules["gap_mm"] = {"measured": gap, "required": p["gap"]}
    expected = {
        "solids": 1,
        "shells": 1,
        "edge_incidence_errors": 0,
        "loose_entities": 0,
        "boundary_euler": 2 - 2 * CATALOG[family]["handles"],
    }
    for facts in (native, imported):
        require(all(facts[k] == v for k, v in expected.items()), "topology")
        require(close(facts["volume_mm3"], volume), "analytic_volume")
    require(all(close(native[k], imported[k]) for k in native), "round_trip")
    if nominal:
        preview()
    if family == "housing":
        from .housing import drawing, section

        areas, contours = section(p)
        rules["axial_section_mm2"] = {"measured_left_to_right": areas}
        if nominal:
            Path("section.svg").write_text(drawing(p, contours, measured))
    return {
        "parameters": p,
        "step": imported,
        "interfaces": measured,
        "rules": rules,
        "expected_volume_mm3": volume,
        "operations": history,
    }


def run(family, parameters):
    nominal = measure(family, parameters, True)
    edits = []
    for name, (lo, _, hi) in CATALOG[family]["ranges"].items():
        for value in (lo, hi):
            if value == parameters[name]:
                continue
            row = measure(family, {**parameters, name: value}, False)
            if family == "clevis" and name == "gap":
                require(
                    close(row["step"]["volume_mm3"], nominal["step"]["volume_mm3"]),
                    "gap_volume",
                )
                require(
                    not close(
                        row["step"]["inertia_mm5"], nominal["step"]["inertia_mm5"]
                    ),
                    "inert_gap",
                )
            else:
                require(
                    not close(row["step"]["volume_mm3"], nominal["step"]["volume_mm3"]),
                    "inert_parameter",
                )
            edits.append(
                {
                    "edit": {name: value},
                    "volume_mm3": row["step"]["volume_mm3"],
                    "step": row["step"],
                    "interfaces": row["interfaces"],
                    "rules": row["rules"],
                }
            )
    return {"nominal": nominal, "regenerations": edits, "kernel": gmsh.__version__}


if __name__ == "__main__":
    os.chdir("/work")
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    try:
        report = run(**loads(Path("job.json").read_bytes()))
        Path("report.json").write_text(json.dumps(report, allow_nan=False))
    finally:
        gmsh.finalize()
