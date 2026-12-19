"""Cross-solve the exact reloaded V13 baseline MSH. No remeshing or inferred loads."""

import math
import subprocess
import tempfile
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import gmsh

from elasticity import solve

from . import reference
from .isolation import ENV, kernel
from .mechanics import check_solution
from .mesh import read_linear
from .run import write
from .strict import loads
from .verification import FIELDS, ROTATION, TOLERANCE, TRANSLATION


def calculate(folder, job):
    path = folder / "part.msh"
    if sha256(path.read_bytes()).hexdigest() != job["mesh_sha256"]:
        raise ValueError("different solver mesh")
    _, points, _, cells, surface = read_linear(path, job["nodes"])
    setup = job["setup"]
    d = SimpleNamespace(
        length=setup["length_mm"],
        width=setup["width_mm"],
        depth=setup["depth_mm"],
        force=setup["force"],
    )
    if len(cells) != job["elements"] or (setup["young"], setup["poisson"]) != (
        70000,
        0.33,
    ):
        raise ValueError("inconsistent solver job")
    result = {}
    for degree in (1, 2):
        direct = solve(
            points,
            cells,
            surface,
            d.length,
            d.width * d.depth,
            {**setup, "displacement_degree": degree},
        )
        check = reference.solve(
            points, cells, d, degree, rotation=ROTATION, translation=TRANSLATION
        )
        result[f"p{degree}"] = {"direct": direct, "reference": check}
    return result


def assess(result, mesh, cad):
    peak = 0.0
    for degree in ("p1", "p2"):
        direct, check = result[degree]["direct"], result[degree]["reference"]
        check_solution(
            {"physics": direct, "geometry": cad, "mesh": mesh, "error": None},
            require_moment=True,
        )
        if not (
            type(check["iterations"]) is int
            and 0 < check["iterations"] <= 12000
            and type(check["relative_residual"]) in (int, float)
            and 0 <= check["relative_residual"] < TOLERANCE
        ):
            raise ValueError("unverified iterative solve")
        for field in FIELDS:
            value = check[field]
            if type(value) not in (int, float) or not 0 < value < math.inf:
                raise ValueError("invalid cross-solve")
            peak = max(peak, abs(direct[field] / value - 1))
    if peak > TOLERANCE or result["p1"]["direct"]["compliance_nmm"] > result["p2"][
        "direct"
    ]["compliance_nmm"] * (1 + 1e-8):
        raise ValueError("cross-solve or enrichment disagreement")
    return peak


def measure(blob, setup, row):
    mesh = row["mesh"]
    job = {
        "setup": setup,
        "mesh_sha256": row["mesh_sha256"],
        "nodes": mesh["nodes"],
        "elements": mesh["elements"],
    }
    if sha256(blob).hexdigest() != job["mesh_sha256"]:
        raise ValueError("mesh digest mismatch")
    response = {"job": job, "status": "unverified", "results": None}
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "part.msh").write_bytes(blob)
        write(folder / "input.json", job)
        try:
            subprocess.run(
                kernel(folder, "paired"),
                env=ENV,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=150,
            )
            result = loads((folder / "result.json").read_bytes())
            if "error" in result:
                return {**response, "error": result["error"]}
            response["results"] = result
            peak = assess(result, mesh, row["facts"])
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            return {**response, "error": type(exc).__name__ + ": " + str(exc)}
    return {
        **response,
        "status": "consistent_discrete",
        "max_relative_difference": peak,
    }


if __name__ == "__main__":
    root = Path("/work")
    gmsh.initialize([], readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        try:
            output = calculate(root, loads((root / "input.json").read_bytes()))
        except Exception as exc:  # noqa: BLE001 - retain numerical failures separately
            output = {"error": type(exc).__name__ + ": " + str(exc)}
        write(root / "result.json", output)
    finally:
        gmsh.finalize()
