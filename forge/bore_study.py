"""Isolate the cost of satisfying the original clevis pin clearance."""

import argparse
import math
from hashlib import sha256
from pathlib import Path
from time import perf_counter

import gmsh

from generate import grid

from .cases import variants
from .inspect import import_step
from .local import validate_screen
from .mesh import audit_file
from .run import attempt, write
from .stress import BRIEFS
from .strict import loads

SIZES = (3.0, 1.0, 0.65, 0.42, 0.32)


def run(root):
    case = next(variants(loads((BRIEFS / "clevis.json").read_text())))
    root.mkdir(parents=True, exist_ok=False)
    write(root / "plan.json", {"case": case, "sizes_mm": SIZES})
    original = attempt(case, root, 30)
    if original["status"] != "pass":
        raise ValueError("reference must pass CAD checks")
    source = root / case["id"] / "part.step"
    rows = []
    gmsh.initialize([], readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        for h in SIZES:
            cad = import_step(source)
            file = root / f"pin-{h}.msh"
            setup = {
                "algorithm3d": 1,
                "threads": 1,
                "order": 1,
                "seed": 1,
                "size": 3.0,
                "minimum_size": h,
            }

            def sizing(dim, tag, x, y, z, lc, minimum=h):
                return min(
                    3.0, minimum + 0.6 * max(0.0, math.hypot(x - 30, z - 10) - 4.0)
                )

            start = perf_counter()
            if h < 3:
                gmsh.model.mesh.setSizeCallback(sizing)
            try:
                mesh, *original_arrays = grid(setup, include_tags=True)
            finally:
                if h < 3:
                    gmsh.model.mesh.removeSizeCallback()
            seconds = perf_counter() - start
            gmsh.write(str(file))
            mesh["audit"] = audit_file(file, mesh, cad, original_arrays, case=case)
            local = mesh["audit"]["local"]
            validate_screen(local, case, mesh)
            pin = local["regions"]["pin"]
            row = {
                "setup": setup,
                "mesh_seconds": seconds,
                "elements": mesh["elements"],
                "global": mesh["audit"]["status"],
                "local": local["status"],
                "mesh_sha256": sha256(file.read_bytes()).hexdigest(),
                "minimum_radius_mm": pin["minimum_radius_mm"],
                "intrusion_mm": pin["radial_intrusion_mm"],
            }
            rows.append(row)
            write(root / "results.json", rows)
    finally:
        gmsh.finalize()
    report = {
        "child": case["child"],
        "contract": case["contract"],
        "gmsh": gmsh.__version__,
        "step_sha256": original["step_sha256"],
        "steps": rows,
    }
    write(root / "report.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    for result in run(parser.parse_args().output)["steps"]:
        print(
            result["setup"]["minimum_size"],
            result["elements"],
            result["minimum_radius_mm"],
            result["local"],
        )
