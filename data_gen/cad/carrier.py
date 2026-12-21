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
        failed = {k for k, v in result["checks"].items() if v["status"] != "pass"}
        # Preserve usable geometry for interface diagnostics on failed walls.
        # No failed component may qualify the assembly, even at a later stage.
        wall_only = result["status"] == "fail" and failed in (
            {"wall_screen"},
            {"thin_planar_web"},
        )
        if result["status"] != "pass" and not wall_only:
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
    fit["checks"]["components"] = all(
        row["status"] == "pass" for row in reports.values()
    )
    fit["accepted"] = fit["accepted"] and fit["checks"]["components"]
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
