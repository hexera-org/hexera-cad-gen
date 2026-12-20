"""Post-hoc curvature study: remesh all eight nominal parts, never change the CAD."""

import argparse
import math
import subprocess
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import gmsh

from generate import grid

from .coverage_parts import LEVELS, VOLUME_LIMIT, population, verify_geometry
from .inspect import import_step
from .isolation import ENV, kernel
from .mesh import audit_file
from .patch_volume import inspect
from .policy import eligibility, experiment
from .replication import ARMS, decision, observe, placed
from .run import write
from .strict import key, loads
from .transfer import feature_error, load_panels

SIZE = LEVELS[0]
LOCAL = {"torus": 0.3, "sphere": 0.5, "prism": 0.65, "frustum": 0.55}


def remesh(folder, job):
    source = folder / "part.step"
    if sha256(source.read_bytes()).hexdigest() != job["step_sha256"]:
        raise ValueError("changed source")
    facts = import_step(source)
    case = job["case"]
    kind, x, y, z, *dims = case["steps"][-2]["shape"]
    minimum = LOCAL[kind]

    def sizing(dim, tag, u, v, w, lc):
        radial = math.hypot(u - x, v - y)
        if kind == "sphere":
            gap = abs(math.hypot(radial, w - z) - dims[0])
        elif kind == "torus":
            gap = abs(math.hypot(radial - dims[0], w - z) - dims[1])
        else:
            height, radius = (
                (dims[1], dims[0]) if kind == "prism" else (dims[2], max(dims[-2:]))
            )
            gap = max(0.0, radial - radius, z - w, w - z - height)
        return min(SIZE, minimum + 0.8 * gap)

    m = gmsh.model.mesh
    gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
    m.setSizeCallback(sizing)
    try:
        mesh, *original = grid(
            {
                **experiment(SIZE, True),
                "size": SIZE,
                "seed": ARMS[job["arm"]],
                "minimum_size": minimum,
            },
            include_tags=True,
        )
    finally:
        m.removeSizeCallback()
    path = folder / "part.msh"
    gmsh.write(str(path))
    mesh["audit"] = audit_file(path, mesh, facts, original, case=case)
    digest = sha256(path.read_bytes()).hexdigest()
    features = inspect(
        folder,
        {
            "nodes": mesh["nodes"],
            "mesh_sha256": digest,
            "arm": job["arm"],
            "steps": job["original_steps"],
        },
    )
    return {"facts": facts, "mesh": mesh, "mesh_sha256": digest, "features": features}


def trial(job):
    root, output, c, t = job
    arm = t["arm"]
    folder = output / arm / c["id"]
    folder.mkdir(parents=True)
    blob = (root / "placements" / str(SIZE) / arm / c["id"] / "part.step").read_bytes()
    if sha256(blob).hexdigest() != t["step_sha256"] or t["cad"] != "pass":
        raise ValueError("incorrect STEP")
    (folder / "part.step").write_bytes(blob)
    moved = placed(c, arm)
    write(
        folder / "job.json",
        {
            "case": {k: moved[k] for k in ("steps", "spec", "values")},
            "step_sha256": t["step_sha256"],
            "arm": arm,
            "original_steps": c["steps"][-2:],
        },
    )
    try:
        with (folder / "log").open("w") as log:
            subprocess.run(
                kernel(folder, "feature_refine", "--worker"),
                env=ENV,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
                timeout=120,
            )
        result = loads((folder / "result.json").read_bytes())
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return {"arm": arm, "error": type(exc).__name__}, None
    row = {
        **moved,
        **result,
        "step_sha256": t["step_sha256"],
        "experiment": {**experiment(SIZE, True), "seed": ARMS[arm]},
        "status": "pass",
        "mesh_outcome": "measured",
    }
    row["eligibility"] = eligibility(row)
    obs = observe(c, SIZE, arm, row)
    if key(obs["geometry"]) != key(t["geometry"]):
        raise ValueError("different STEP body")
    verify_geometry(c, obs["geometry"])
    return obs, result["features"]


def settings():
    return {
        "development_only": True,
        "nominal_only": True,
        "size_mm": SIZE,
        "local_mm": LOCAL,
        "slope": 0.8,
        "extend_from_boundary": False,
        "arms": list(ARMS.items()),
        "feature_limit": VOLUME_LIMIT,
    }


def verify(dataset, data):
    if key(data["plan"]) != key(settings()):
        raise ValueError("changed sizing experiment")
    panels = load_panels(dataset)
    for (_, cs), entry in zip(population(), data["entries"], strict=True):
        c = cs[0]
        old = panels[c["child"], c["contract"], SIZE]
        trials = entry["trials"]
        if (
            entry["child"] != c["child"]
            or entry["worst_error"] != feature_error(c, entry)
            or entry["decision"]
            != (
                "unverified"
                if any(t.get("error") for t in trials)
                else decision(trials)
            )
        ):
            raise ValueError("inconsistent refinement")
        for t, b in zip(trials, old["trials"], strict=True):
            if t["arm"] != b["arm"] or (
                not t.get("error")
                and any(t[k] != b[k] for k in ("geometry", "cad", "step_sha256"))
            ):
                raise ValueError("changed CAD in refinement")


def bundle(dataset, work, output):
    data = loads((work / "refined.json").read_bytes())
    verify(dataset, data)
    output.mkdir(parents=True, exist_ok=False)
    with ZipFile(output / "meshes.zip", "x", compression=ZIP_DEFLATED) as z:
        for (_, cs), entry in zip(population(), data["entries"], strict=True):
            for t in entry["trials"]:
                if t.get("error"):
                    continue
                name = Path(t["arm"]) / cs[0]["id"] / "part.msh"
                body = (work / name).read_bytes()
                if sha256(body).hexdigest() != t["mesh_sha256"]:
                    raise ValueError("changed refined mesh")
                z.writestr(str(name), body)
    write(output / "refined.json", data)
    write(
        output / "sha256.json",
        {p.name: sha256(p.read_bytes()).hexdigest() for p in output.iterdir()},
    )


def run(root, dataset, output, workers):
    panels = load_panels(dataset)
    cases = [cs[0] for _, cs in population()]
    output.mkdir(parents=True, exist_ok=False)
    write(output / "plan.json", settings())
    jobs = [
        (root, output, c, t)
        for c in cases
        for t in panels[c["child"], c["contract"], SIZE]["trials"]
    ]
    entries = []
    with ThreadPoolExecutor(workers) as pool:
        results = pool.map(trial, jobs)
        for c in cases:
            trials, features = zip(*(next(results) for _ in ARMS), strict=True)
            entry = {"child": c["child"], "trials": trials, "features": features}
            error = feature_error(c, entry)
            status = (
                "unverified"
                if any(t.get("error") for t in trials)
                else decision(trials)
            )
            entry.update(decision=status, worst_error=error)
            entries.append(entry)
            print(c["family"], status, error, flush=True)
    write(output / "refined.json", {"plan": settings(), "entries": entries})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=5)
    parser.add_argument("paths", type=Path, nargs="*")
    args = parser.parse_args()
    if args.worker:
        work = Path("/work")
        gmsh.initialize([], readConfigFiles=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            write(
                work / "result.json",
                remesh(work, loads((work / "job.json").read_bytes())),
            )
        finally:
            gmsh.finalize()
    elif len(args.paths) == 3:
        run(*args.paths, args.workers)
        bundle(args.paths[1], args.paths[2], args.paths[1] / "refinement")
    else:
        parser.error("provide harvest, dataset and fresh output directory")
