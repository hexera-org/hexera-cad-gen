"""Execute paired CAD interventions. The manifest is written before native work."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import gmsh
import numpy as np

from designs import ACTIONS, DESIGNS, SIZES, construct, plan
from elasticity import solve


def grid(setup, *, include_tags=False):
    size = setup["size"]
    for name, value in {
        "Mesh.MeshSizeMin": setup.get("minimum_size", size),
        "Mesh.MeshSizeMax": size,
        "Mesh.Algorithm3D": setup["algorithm3d"],
        "Mesh.ElementOrder": setup["order"],
        "Mesh.RandomSeed": setup["seed"],
        "General.NumThreads": setup["threads"],
    }.items():
        gmsh.option.setNumber(name, value)
    m = gmsh.model.mesh
    m.generate(3)
    tags, xyz, _ = m.getNodes()
    points = xyz.reshape(-1, 3)
    if set(m.getElementTypes(3)) != {4} or set(m.getElementTypes(2)) != {2}:
        raise ValueError("expected first-order tetrahedra and triangles")
    tetra, vertices = m.getElementsByType(4)
    _, triangles = m.getElementsByType(2)
    order = np.argsort(tags)

    def indices(ids, width):
        positions = order[np.searchsorted(tags[order], ids)]
        if not np.array_equal(tags[positions], ids):
            raise ValueError("unresolved node tag")
        return positions.reshape(-1, width)

    cells = indices(vertices, 4)
    surface = indices(triangles, 3)
    quality = m.getElementQualities(tetra, "minSICN")
    volumes = m.getElementQualities(tetra, "volume")
    if not (
        len(tetra)
        and np.isfinite(quality).all()
        and quality.min() > 0
        and volumes.min() > 0
    ):
        raise ValueError("invalid tetrahedral mesh")
    facts = {
        "nodes": len(tags),
        "elements": len(tetra),
        "min_sicn": float(quality.min()),
        "p01_sicn": float(np.quantile(quality, 0.01)),
        "volume_mm3": float(volumes.sum()),
    }
    if include_tags:
        return facts, tags, points, cells, surface
    return facts, points, cells, surface


def execute(d, action, size, directory=None):
    row = plan(d, action, size)
    row.update(
        geometry=None, mesh=None, physics=None, seconds={}, error=None, status="ok"
    )
    stage = "geometry"
    start = perf_counter()
    try:
        gmsh.clear()
        gmsh.model.add(d.family)
        row[stage] = construct(d, action)
        if directory:
            gmsh.write(str(directory / "part.step"))
        row["seconds"][stage] = perf_counter() - start
        stage, start = "mesh", perf_counter()
        row[stage], points, cells, surface = grid(row["setup"])
        if directory:
            gmsh.write(str(directory / "part.msh"))
        row["seconds"][stage] = perf_counter() - start
        stage, start = "physics", perf_counter()
        row[stage] = solve(
            points, cells, surface, d.length, d.width * d.depth, row["setup"]
        )
    except Exception as exc:  # noqa: BLE001 - preserve even untyped Gmsh exceptions as failed rows
        row.update(status=stage + "_error", error=f"{type(exc).__name__}: {exc}")
    row["seconds"][stage] = perf_counter() - start
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output", type=Path, help="new run directory; never overwrites a run"
    )
    parser.add_argument(
        "--export", action="store_true", help="also write STEP and MSH per case"
    )
    args = parser.parse_args()
    jobs = [(d, a, h) for d in DESIGNS for h in SIZES for a in ACTIONS]
    args.output.mkdir(parents=True, exist_ok=False)
    manifest = [plan(*job) for job in jobs]
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    gmsh.initialize([], readConfigFiles=False)
    failed = 0
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        with (args.output / "rows.jsonl").open("x") as out:
            for d, a, h in jobs:
                directory = None
                if args.export:
                    directory = args.output / f"{d.family}-{a}-{h}"
                    directory.mkdir()
                row = execute(d, a, h, directory)
                print(json.dumps(row, allow_nan=False), file=out, flush=True)
                if row["status"] != "ok":
                    print(d.family, a, h, row["error"])
                    failed += 1
    finally:
        gmsh.finalize()
    print(f"{len(jobs)} attempts; {failed} errors")
    return int(failed > 0)


if __name__ == "__main__":
    raise SystemExit(main())
