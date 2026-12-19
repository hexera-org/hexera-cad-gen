"""One disposable kernel process per attempt. Stdout is not a data channel."""

import json
import sys
from hashlib import sha256
from pathlib import Path
from time import perf_counter

import gmsh

from generate import grid

from .crosscheck import compare, gauge_conflicts
from .inspect import import_step, inspect_step, shape_facts, verdict
from .mesh import audit_file
from .policy import eligibility, experiment, selection
from .program import build


def measure(case, directory, mesh_size=None, research=False, *, seed=1):
    path = directory / "part.step"
    row = {
        "status": "unverified",
        "trace": [],
        "seconds": {},
        "mesh": None,
        "gmsh": gmsh.__version__,
        "experiment": {**experiment(mesh_size, research), "seed": seed},
        "mesh_outcome": "unverified_cad",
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
        if result["structure"] == "pass":
            result["checks"].update(gauge_conflicts(case, result["checks"]))
        # Reload to exclude any temporary solid remaining from a failed fixture.
        import_step(path)
        result["crosscheck"] = compare(result["facts"]["bounds"], case["steps"])
        row.update(result)
        ineffective = [s["id"] for s in row["trace"] if not s["effective"]]
        row["checks"]["effective_steps"] = {
            "status": "fail" if ineffective else "pass",
            "ineffective": ineffective,
        }
        row["status"] = verdict(row["checks"])
        comparison = row["crosscheck"]["status"]
        if comparison == "disagreement" or (
            comparison != "consistent" and row["status"] == "pass"
        ):
            row["status"] = "unverified"
        row["mesh_outcome"] = selection(row, mesh_size, research)
        if row["mesh_outcome"] == "attempt":
            row["seconds"][stage] = perf_counter() - start
            stage, start = "mesh", perf_counter()
            # Preserve CAD evidence if the native mesh process exits or times out.
            row["mesh_outcome"] = "interrupted"
            temp = directory / "cad.tmp"
            temp.write_text(json.dumps(row, allow_nan=False))
            temp.replace(directory / "cad.json")
            # Never mesh a residual Boolean probe or the pre-export in-memory solid.
            import_step(path)
            row["mesh_outcome"] = "generation_error"
            mesh, tags, points, cells, surface = grid(
                {
                    "size": mesh_size,
                    **{
                        k: row["experiment"][k]
                        for k in ("algorithm3d", "threads", "seed", "order")
                    },
                },
                include_tags=True,
            )
            original = (tags, points, cells, surface)
            row["mesh_outcome"] = "export_error"
            gmsh.write(str(directory / "part.msh"))
            row["mesh_sha256"] = sha256(
                (directory / "part.msh").read_bytes()
            ).hexdigest()
            row["seconds"][stage] = perf_counter() - start
            stage, start = "mesh_audit", perf_counter()
            row["mesh_outcome"] = "audit_error"
            row["mesh"] = mesh
            mesh["audit"] = audit_file(
                directory / "part.msh",
                mesh,
                row["facts"],
                original,
                case=case,
                pocket=row["checks"].get("rectangular_pocket", {}).get("actual"),
            )
            row["mesh_outcome"] = "measured"
    except Exception as exc:  # noqa: BLE001 - retain all native failures as evidence
        row["error"] = {"stage": stage, "reason": f"{type(exc).__name__}: {exc}"}
    row["seconds"][stage] = perf_counter() - start
    row["eligibility"] = eligibility(row)
    return row


if __name__ == "__main__":
    work = Path(sys.argv[1])
    payload = json.loads((work / "input.json").read_text())
    gmsh.initialize([], readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        result = measure(
            payload["case"],
            work,
            payload["mesh_size"],
            payload["research"],
            seed=payload.get("seed", 1),
        )
    finally:
        gmsh.finalize()
    (work / "result.json").write_text(json.dumps(result, allow_nan=False))
