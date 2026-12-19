"""Separate, post-hoc yoke mesh intervention on the unchanged V13 STEP payloads."""

import argparse
import math
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import gmsh

from generate import grid

from . import paired
from .branch_data import FEATURE_LIMIT, bore_errors, comparison, public
from .branches import LEVELS, forks, population
from .inspect import import_step
from .isolation import ENV, kernel
from .mesh import audit_file
from .policy import eligibility, experiment
from .recheck import step_payload
from .replication import ARMS, decision, observe, placed
from .run import write
from .shared import LOCAL_FACTOR
from .strict import key, loads
from .transitions import measurements


def remesh(work, job):
    case, h, seed = job["case"], job["size_mm"], job["seed"]
    path = work / "part.step"
    if sha256(path.read_bytes()).hexdigest() != job["step_sha256"]:
        raise ValueError("changed STEP")
    facts = import_step(path)
    axis, x, y, z, _, radius = case["steps"][-1]["shape"]
    if axis not in ("x", "y"):
        raise ValueError("unexpected bearing orientation")
    minimum = radius * LOCAL_FACTOR

    def sizing(dim, tag, u, v, w, lc):
        gap = abs(math.hypot(u - x if axis == "y" else v - y, w - z) - radius)
        return min(h, minimum + 0.7 * gap)

    m = gmsh.model.mesh
    gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
    m.setSizeCallback(sizing)
    try:
        mesh, *original = grid(
            {**experiment(h, True), "size": h, "seed": seed, "minimum_size": minimum},
            include_tags=True,
        )
    finally:
        m.removeSizeCallback()
    output = work / "part.msh"
    gmsh.write(str(output))
    mesh["audit"] = audit_file(output, mesh, facts, original, case=case)
    return {
        "mesh": mesh,
        "mesh_sha256": sha256(output.read_bytes()).hexdigest(),
        "facts": facts,
    }


def trial(job):
    root, output, case, source, size, arm = job
    moved = placed(case, arm)
    folder = output / str(size) / arm / case["id"]
    folder.mkdir(parents=True, exist_ok=False)
    blob = (
        root / "placements" / str(size) / arm / case["id"] / "part.step"
    ).read_bytes()
    digest = sha256(blob).hexdigest()
    expected = source["panel"]["trials"][list(ARMS).index(arm)]
    if expected["cad"] != "pass" or digest != expected["step_sha256"]:
        raise ValueError("unverified or changed source geometry")
    if (
        arm == "baseline"
        and sha256(b"".join(step_payload(blob))).hexdigest()
        != source["step_payload_sha256"]
    ):
        raise ValueError("different archived STEP")
    (folder / "part.step").write_bytes(blob)
    write(
        folder / "input.json",
        {
            "case": {k: moved[k] for k in ("steps", "spec", "values")},
            "size_mm": size,
            "seed": ARMS[arm],
            "step_sha256": digest,
        },
    )
    try:
        with (folder / "worker.log").open("w") as log:
            subprocess.run(
                kernel(folder, "yoke_refine", "--worker"),
                env=ENV,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=90,
                check=True,
            )
        result = loads((folder / "result.json").read_bytes())
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        return {"arm": arm, "error": type(exc).__name__}
    row = {
        **moved,
        **result,
        "status": "pass",
        "experiment": {**experiment(size, True), "seed": ARMS[arm]},
        "step_sha256": digest,
        "mesh_outcome": "measured",
    }
    row["eligibility"] = eligibility(row)
    obs = observe(case, size, arm, row)
    if key(obs["geometry"]) != key(expected["geometry"]):
        raise ValueError("changed solid on reload")
    outcome = {"outcome": "measured", "measurements": measurements(row, moved)}
    mesh = row["mesh"]
    return {
        **obs,
        "bore_error": bore_errors(moved, outcome),
        "nodes": mesh["nodes"],
        "mesh_volume_mm3": mesh["volume_mm3"],
        "min_sicn": mesh["min_sicn"],
        "facts": row["facts"],
        "gauges": outcome["measurements"],
    }


def solve(job):
    folder, setup, entry = job
    first = entry["trials"][0]
    mesh = {
        "nodes": first["nodes"],
        "elements": first["elements"],
        "min_sicn": first["min_sicn"],
        "volume_mm3": first["mesh_volume_mm3"],
    }
    return paired.measure(
        (folder / "part.msh").read_bytes(), setup, {**first, "mesh": mesh}
    )


def verdict(trials):
    if [t["arm"] for t in trials] != list(ARMS):
        raise ValueError("incomplete refinement panel")
    if any(t.get("error") for t in trials):
        return "unverified"
    status = decision(trials)
    if status == "replicated_screen" and not all(
        type(t["bore_error"]) in (int, float) and 0 <= t["bore_error"] <= FEATURE_LIMIT
        for t in trials
    ):
        return "feature_review"
    return status


def study():
    doc, setup, cases = next(d for d in population() if d[0]["family"] == "yoke")
    return doc, setup, [c for c in cases if not c["target"]]


def analyze(entries):
    doc, setup, cases = study()
    states = {}
    for (c, h), e in zip([(c, h) for h in LEVELS for c in cases], entries, strict=True):
        if (c["child"], h, verdict(e["trials"])) != (
            e["child"],
            e["size_mm"],
            e["decision"],
        ):
            raise ValueError("unmatched refined result")
        first = e["trials"][0]
        p = e["physics"]
        if e["decision"] == "replicated_screen":
            if not p or p["job"] != {
                "setup": setup,
                **{k: first[k] for k in ("nodes", "elements", "mesh_sha256")},
            }:
                raise ValueError("unmatched refined solution")
            if p["status"] == "consistent_discrete":
                mesh = {**first, "volume_mm3": first["mesh_volume_mm3"]}
                if (
                    paired.assess(p["results"], mesh, first["facts"])
                    != p["max_relative_difference"]
                ):
                    raise ValueError("inconsistent structural comparison")
            elif p["status"] != "unverified" or not p.get("error"):
                raise ValueError("unverified solve without reason")
        elif p is not None:
            raise ValueError("ineligible refined mesh")
        states[c["child"], h] = {**first, "physics": p}
    effects = [
        {
            "parent": a["child"],
            "child": b["child"],
            **comparison(states, a["child"], b["child"]),
        }
        for a, options in forks(doc, cases)
        for b in options
        if a != b
    ]
    return {
        "panels": dict(Counter(e["decision"] for e in entries)),
        "effects": effects,
        "decisions": dict(Counter(e["status"] for e in effects)),
        "solves": dict(
            Counter(e["physics"]["status"] for e in entries if e["physics"])
        ),
    }


def policy(digest, setup, cases):
    return {
        "source_sha256": digest,
        "setup": setup,
        "children": [c["child"] for c in cases],
        "sizes_mm": list(LEVELS),
        "arms": list(ARMS.items()),
        "local_factor": LOCAL_FACTOR,
        "slope": 0.7,
        "relative_limit": FEATURE_LIMIT,
        "development_only": True,
        "physical_validation": False,
    }


def sources(dataset):
    manifest = loads((dataset / "manifest.json").read_bytes())
    source = (dataset / "states.jsonl").read_bytes()
    digest = sha256(source).hexdigest()
    if digest != manifest["sha256"]["states.jsonl"]:
        raise ValueError("changed source data")
    states = {(r["child"], r["size_mm"]): r for r in map(loads, source.splitlines())}
    _, setup, cases = study()
    return states, policy(digest, setup, cases)


def verify(dataset, data):
    states, plan = sources(dataset)
    if key(data["plan"]) != key(plan) or key(data["report"]) != key(
        analyze(data["entries"])
    ):
        raise ValueError("changed refinement plan or report")
    _, _, cases = study()
    index = {c["child"]: c for c in cases}
    for e in data["entries"]:
        old = states[e["child"], e["size_mm"]]
        for t, prior in zip(e["trials"], old["panel"]["trials"], strict=True):
            if t.get("error"):
                continue
            c = placed(index[e["child"]], t["arm"])
            radius = bore_errors(
                c, {"outcome": "measured", "measurements": t["gauges"]}
            )
            if (
                any(t[k] != prior[k] for k in ("arm", "cad", "step_sha256", "geometry"))
                or prior["cad"] != "pass"
                or radius != t["bore_error"]
                or t["facts"]["volume_mm3"] != prior["geometry"]["volume_mm3"]
                or not math.isclose(
                    abs(t["mesh_volume_mm3"] / t["facts"]["volume_mm3"] - 1),
                    t["gauges"]["relative_volume_error"],
                    abs_tol=1e-12,
                )
            ):
                raise ValueError("unmatched refined measurement")


def transitions(dataset, data):
    """Comparable interventions only; keep all excluded comparisons in the report."""
    verify(dataset, data)
    graph = loads((dataset / "graphs.json").read_bytes())
    _, setup, cases = study()
    lookup = {c["child"]: c for c in cases}
    for effect in data["report"]["effects"]:
        if effect["status"] != "stable_screen":
            continue
        a, b = effect["parent"], effect["child"]
        for h, delta in zip(LEVELS, effect["p2"]["delta"], strict=True):
            x = public(lookup[a], lookup[b], graph[a], setup, h)
            x["mesher"].update(
                bearing_radius_factor=LOCAL_FACTOR,
                growth=0.7,
                extend_from_boundary=False,
            )
            yield (
                x,
                {"paired_p2_relative_change": delta},
                {"family": "yoke", "parent": a, "child": b, "size_mm": h},
            )


def bundle(dataset, work, output):
    """Retain the exact refined solver inputs alongside measurement evidence."""
    data = loads((work / "refined.json").read_bytes())
    verify(dataset, data)
    names = {c["child"]: c["id"] for c in study()[2]}
    output.mkdir(parents=True, exist_ok=False)
    with ZipFile(output / "baseline.zip", "x", compression=ZIP_DEFLATED) as z:
        for entry in data["entries"]:
            first = entry["trials"][0]
            if first.get("error"):
                continue
            path = (
                work
                / str(entry["size_mm"])
                / "baseline"
                / names[entry["child"]]
                / "part.msh"
            )
            body = path.read_bytes()
            if sha256(body).hexdigest() != first["mesh_sha256"]:
                raise ValueError("changed refined mesh")
            z.writestr(str(entry["size_mm"]) + "/" + entry["child"] + ".msh", body)
    write(output / "refined.json", data)
    write(output / "targets.json", list(transitions(dataset, data)))
    write(
        output / "sha256.json",
        {p.name: sha256(p.read_bytes()).hexdigest() for p in output.iterdir()},
    )


def run(root, dataset, output, workers):
    _, setup, cases = study()
    states, plan = sources(dataset)
    output.mkdir(parents=True, exist_ok=False)
    write(output / "plan.json", plan)
    jobs = [
        (root, output, c, states[c["child"], h], h, arm)
        for h in LEVELS
        for c in cases
        for arm in ARMS
    ]
    entries = []
    with ThreadPoolExecutor(workers) as pool:
        results = pool.map(trial, jobs)
        for _, _, c, _, h, _ in jobs[:: len(ARMS)]:
            trials = [next(results) for _ in ARMS]
            entries.append(
                {
                    "child": c["child"],
                    "size_mm": h,
                    "trials": trials,
                    "decision": verdict(trials),
                    "physics": None,
                }
            )
    write(output / "meshes.json", entries)
    print(Counter(e["decision"] for e in entries), flush=True)
    selected = [
        (output / str(h) / "baseline" / c["id"], setup, e)
        for e, (_, _, c, _, h, _) in zip(entries, jobs[:: len(ARMS)], strict=True)
        if e["decision"] == "replicated_screen"
    ]
    with ThreadPoolExecutor(min(3, workers)) as pool:
        for job, solution in zip(selected, pool.map(solve, selected), strict=True):
            job[-1]["physics"] = solution
            write(job[0] / "physics.json", solution)
    report = analyze(entries)
    result = {"plan": plan, "entries": entries, "report": report}
    verify(dataset, result)
    write(output / "refined.json", result)
    print(report["solves"], report["decisions"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument(
        "--bundle",
        action="store_true",
        help="package: dataset, completed refinement, new destination",
    )
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=5)
    parser.add_argument("paths", type=Path, nargs="*")
    args = parser.parse_args()
    if args.worker:
        directory = Path("/work")
        gmsh.initialize([], readConfigFiles=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            write(
                directory / "result.json",
                remesh(directory, loads((directory / "input.json").read_bytes())),
            )
        finally:
            gmsh.finalize()
    elif args.bundle and len(args.paths) == 3:
        bundle(*args.paths)
    elif len(args.paths) == 3:
        run(*args.paths, args.workers)
    else:
        parser.error("provide harvest, dataset and new output directory")
