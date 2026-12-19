"""Verify frozen V9 measurements against regenerated meshes and a second assembly."""

import argparse
import math
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import gmsh
import numpy as np

from designs import DESIGNS, plan

from . import reference, shared
from .isolation import ENV, ROOT, kernel
from .run import write
from .strict import key, loads

ROTATION = np.array([[1, 2, 2], [2, 1, -2], [-2, 2, -1]]) / 3
TRANSLATION = [100.0, -50.0, 70.0]
TOLERANCE = 1e-7
FIELDS = (
    "compliance_nmm",
    "energy_nmm",
    "max_displacement_mm",
    "integrated_volume_mm3",
)
FROZEN = {
    "uniform": (
        "381f18cf4028fdb34e6949a307e09c2a0badd85153e7aec0de0ae04383c51cd0",
        "c32e4afcd8903a17b480d97071be7334fd544b7b192fe15af89f86776b32dd1f",
    ),
    "local": (
        "43f6a85bda96cb19a01993ec08726a647a789db3929ca61436028196ce7859f7",
        "5fcc6c374c449282020bdb9010ced83681a6abcfdbaa8c4fa92f6d1507fcecb7",
    ),
}


def originals():
    rows = []
    for mode, (plan_hash, pairs_hash) in FROZEN.items():
        root = ROOT / "data/v9" / mode
        manifest = loads((root / "plan.json").read_bytes())
        pairs = loads((root / "pairs.json").read_bytes())
        expected = [
            plan(d, a, h)
            for d in DESIGNS
            for h in shared.LEVELS
            for a in shared.ACTIONS
        ]
        if (
            key(manifest) != plan_hash
            or key(pairs) != pairs_hash
            or key(expected) != key(manifest["cases"])
        ):
            raise ValueError("frozen problem or measurements changed")
        shared.assess(pairs)
        rows.extend(pairs)
    return rows


def reproduce(d, size, focused):
    # No saved observations are mounted in the worker. Only mesh generation
    # is shared. The reference solver derives interfaces from cell incidence.
    _, points, stock, extra, ends, _ = shared.partition(d, size, focused=focused)
    result = {
        "family": d.family,
        "size_mm": size,
        "focused": focused,
        "stock_sha256": shared.digest(points, stock),
        "ends_sha256": shared.digest(points[ends]),
        "actions": {},
    }
    for action, domain in zip(
        shared.ACTIONS, (stock, np.vstack((stock, extra))), strict=True
    ):
        nodes, indices = np.unique(domain, return_inverse=True)
        xyz = points[nodes]
        cells = indices.reshape(-1, 4)
        row = {"mesh_sha256": shared.digest(xyz, cells), "elements": len(cells)}
        for degree in (1, 2):
            row[f"p{degree}"] = reference.solve(
                xyz, cells, d, degree, rotation=ROTATION, translation=TRANSLATION
            )
        result["actions"][action] = row
    return result


def compare(saved, measured):
    for field in ("family", "size_mm", "focused", "stock_sha256", "ends_sha256"):
        if saved[field] != measured[field]:
            raise ValueError("different problem or interface")
    worst = dict.fromkeys(FIELDS, 0.0)
    for action in shared.ACTIONS:
        old, new = saved["actions"][action], measured["actions"][action]
        if (
            old["mesh_sha256"] != new["mesh_sha256"]
            or old["elements"] != new["elements"]
        ):
            raise ValueError("different discrete domain")
        for degree in ("p1", "p2"):
            entry = new[degree]
            if not (
                type(entry["iterations"]) is int
                and 0 < entry["iterations"] <= 12000
                and type(entry["relative_residual"]) in (int, float)
                and 0 <= entry["relative_residual"] < TOLERANCE
            ):
                raise ValueError("unverified iterative solve")
            for field in FIELDS:
                a, b = old[degree][field], entry[field]
                if not all(
                    type(v) in (float, int) and math.isfinite(v) and v > 0
                    for v in (a, b)
                ):
                    raise ValueError("invalid reference quantity")
                worst[field] = max(worst[field], abs(a / b - 1))
    return worst


def assess(measurements):
    worst = dict.fromkeys(FIELDS, 0.0)
    failures = []
    compared = 0
    for saved, row in zip(originals(), measurements, strict=True):
        case = [saved[k] for k in ("family", "size_mm", "focused")]
        if case != [row[k] for k in ("family", "size_mm", "focused")]:
            raise ValueError("unpaired reference job")
        if "error" in row:
            failures.append([*case, row["error"]])
            continue
        errors = compare(saved, row)
        compared += 4
        for name, value in errors.items():
            worst[name] = max(worst[name], value)
        if max(errors.values()) > TOLERANCE:
            failures.append([*case, "disagreement"])
    return {
        "status": "unverified" if failures else "consistent_discrete_systems",
        "compared_solves": compared,
        "failures": failures,
        "max_relative_difference": worst if compared else None,
        "measurements": key(measurements),
        "physical_validation": False,
    }


def run(root, workers):
    jobs = [{k: r[k] for k in ("family", "size_mm", "focused")} for r in originals()]
    root.mkdir(parents=True, exist_ok=False)
    write(
        root / "plan.json",
        {
            "jobs": jobs,
            "rotation": ROTATION.tolist(),
            "translation_mm": TRANSLATION,
            "relative_threshold": TOLERANCE,
            "frozen": FROZEN,
            "source": {
                f: key((ROOT / f).read_text())
                for f in (
                    "designs.py",
                    "generate.py",
                    "forge/reference.py",
                    "forge/verification.py",
                    "forge/shared.py",
                )
            },
        },
    )

    def trial(job):
        folder = root / (
            "{}-{}-{}".format(job["family"], job["size_mm"], job["focused"])
        )
        folder.mkdir()
        write(folder / "input.json", job)
        try:
            with (folder / "worker.log").open("w") as log:
                subprocess.run(
                    kernel(folder, "verification", "--worker"),
                    env=ENV,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=160,
                    check=True,
                )
            return loads((folder / "result.json").read_bytes())
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            return {**job, "error": type(exc).__name__}

    with ThreadPoolExecutor(workers) as pool:
        rows = list(pool.map(trial, jobs))
    write(root / "measurements.json", rows)
    report = assess(rows)
    write(root / "report.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?", type=Path)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--workers", type=int, choices=(1, 2, 3, 4), default=2)
    args = parser.parse_args()
    if args.worker:
        work = Path("/work")
        job = loads((work / "input.json").read_bytes())
        design = next(d for d in DESIGNS if d.family == job["family"])
        gmsh.initialize([], readConfigFiles=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            write(
                work / "result.json", reproduce(design, job["size_mm"], job["focused"])
            )
        finally:
            gmsh.finalize()
    elif args.output:
        report = run(args.output, args.workers)
        print(report)
        raise SystemExit(int(bool(report["failures"])))
    else:
        parser.error("expected output directory")
