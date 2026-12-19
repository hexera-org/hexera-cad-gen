"""One disposable kernel process per attempt. Stdout is not a data channel."""

import json
import sys
from hashlib import sha256
from pathlib import Path
from time import perf_counter

import gmsh

from generate import grid

from .inspect import import_step, inspect_step, shape_facts
from .mesh import audit_file
from .program import build


def measure(case, directory, mesh_size=None):
    path = directory / "part.step"
    row = {
        "status": "unverified",
        "trace": [],
        "seconds": {},
        "mesh": None,
        "gmsh": gmsh.__version__,
    }
    stage = "build"
    start = perf_counter()
    try:
        gmsh.clear()
        gmsh.model.add("candidate")
        build(case["steps"], row["trace"])
        before = shape_facts()
        row["before"] = before
        gmsh.write(str(path))
        row["step_sha256"] = sha256(path.read_bytes()).hexdigest()
        row["seconds"][stage] = perf_counter() - start
        stage, start = "validate", perf_counter()
        result = inspect_step(path, case["spec"], case["values"], before)
        row.update(result)
        ineffective = [s["id"] for s in row["trace"] if not s["effective"]]
        row["checks"]["effective_steps"] = {
            "status": "fail" if ineffective else "pass",
            "ineffective": ineffective,
        }
        if ineffective:
            row["status"] = "fail"
        if mesh_size and row["status"] == "pass":
            row["seconds"][stage] = perf_counter() - start
            stage, start = "mesh", perf_counter()
            # Never mesh a residual Boolean probe or the pre-export in-memory solid.
            import_step(path)
            mesh, tags, points, cells, surface = grid(
                {
                    "size": mesh_size,
                    "algorithm3d": 1,
                    "threads": 1,
                    "seed": 1,
                    "order": 1,
                },
                include_tags=True,
            )
            original = (tags, points, cells, surface)
            gmsh.write(str(directory / "part.msh"))
            mesh["audit"] = audit_file(
                directory / "part.msh", mesh, row["facts"], original
            )
            row["mesh_sha256"] = sha256(
                (directory / "part.msh").read_bytes()
            ).hexdigest()
            row["mesh"] = mesh
    except Exception as exc:  # noqa: BLE001 - retain all native failures as evidence
        row["error"] = {"stage": stage, "reason": f"{type(exc).__name__}: {exc}"}
    row["seconds"][stage] = perf_counter() - start
    return row


if __name__ == "__main__":
    work = Path(sys.argv[1])
    payload = json.loads((work / "input.json").read_text())
    gmsh.initialize([], readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        result = measure(payload["case"], work, payload["mesh_size"])
    finally:
        gmsh.finalize()
    (work / "result.json").write_text(json.dumps(result, allow_nan=False))
