"""Replay the V20 dependency chain as an editable, CAD-only assembly."""

import json
from itertools import combinations
from pathlib import Path

import gmsh

from .. import flange, flange_check
from ..strict import loads
from ..worker import measure


def inspect_assembly(root, od, stage=3):
    parts = flange.assembly(od, stage)
    features = {}
    reports = {}
    paths = {}
    for role, case in parts.items():
        folder = root / role
        folder.mkdir()
        result = measure(case, folder)
        if result["status"] != "pass":
            raise ValueError(f"component failure: {role}")
        reports[role] = result
        paths[role] = folder / "part.step"
        features[role] = flange_check.rims(paths[role])
    overlaps = {
        f"{a}_{b}": flange_check.overlap(paths[a], paths[b])
        for a, b in combinations(sorted(parts), 2)
    }
    requirements = flange.plan()["requirements"]
    fit = flange_check.evaluate({"od_mm": od}, features, overlaps, requirements)
    return {
        "od_mm": od,
        "stage": stage,
        "frame": "assembled_z_mm",
        "requirements": requirements,
        "interfaces": fit,
        "rims_xy_z_radius_mm": features,
        "components": reports,
    }


if __name__ == "__main__":
    root = Path("/work")
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    try:
        report = inspect_assembly(root, **loads((root / "job.json").read_bytes()))
        (root / "report.json").write_text(json.dumps(report, allow_nan=False))
    finally:
        gmsh.finalize()
