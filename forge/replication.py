"""Offline V9 placement/mesher challenge. Replicates are NOT new designs."""

import argparse
import json
import math
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path

import gmsh
import numpy as np

from .cases import variants
from .inspect import requirements
from .invariants import qualify
from .isolation import ROOT
from .policy import eligibility, experiment
from .program import resolve
from .run import attempt, write
from .strict import key, loads

ARMS = {"baseline": 1, "translate_x100": 1, "rotate_z90": 1, "seed_73": 73}
SIZES = (3.0, 6.0, 15.0)
ROTATION = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]])

# Only these measured panels may be joined to development exports. Never
# count an arbitrary matching case name or a restamped report as replication.
PUBLISHED = "0f6da48dd9f20b7235045703037b6872278af01cf859a2bef2cde084a4449ec5"


def published_panels():
    root = ROOT / "data/v12/placements"
    panels = list(map(loads, (root / "panels.jsonl").read_bytes().splitlines()))
    if key(panels) != PUBLISHED:
        raise ValueError("unexpected replication cohort")
    return {(p["child"], p["contract"], p["size_mm"]): p for p in panels}


def matched_decision(index, case, row):
    """A raw screened observation can still be ineligible for the replicated target."""
    size = row["experiment"]["size_mm"]
    panel = index.get((case["child"], case["contract"], size))
    if (
        not panel
        or panel["parent"] != case["parent"]
        or panel["case"] != case["id"]
        or row["experiment"] != experiment(size, True)
    ):
        return "not_replicated"
    fresh = observe(case, size, "baseline", row)
    old = panel["trials"][0]
    # A newly regenerated STEP has a different FILE_NAME timestamp. Archive
    # replay already verifies its body. Match MSH bytes and every other field.
    if key({**fresh, "step_sha256": None}) != key({**old, "step_sha256": None}):
        return "not_replicated"
    return decision(panel["trials"])


def transform(shape, arm):
    kind, x, y, z, *dims = shape
    if arm == "translate_x100":
        return [kind, x + 100, y, z, *dims]
    if arm != "rotate_z90":
        raise ValueError("unsupported placement")
    if kind == "box":
        dx, dy, dz = dims
        return [kind, -y - dy, x, z, dy, dx, dz]
    if kind in ("sphere", "torus"):
        return [kind, -y, x, z, *dims]
    if kind in ("rotbox", "prism"):
        return [kind, -y, x, z, *dims[:3], (dims[3] + 270) % 360 - 180]
    if kind in ("cylinder", "frustum"):
        return [kind, -y, x, z, -dims[1], dims[0], *dims[2:]]
    # Axis primitives only allow positive lengths, so reverse a rotated Y.
    axis = kind[-1]
    start = -y - dims[0] if axis == "y" else -y
    return [kind[:-1] + {"x": "y", "y": "x", "z": "z"}[axis], start, x, z, *dims]


def placed(case, arm):
    if arm not in ARMS:
        raise ValueError("unknown arm")
    if arm in ("baseline", "seed_73"):
        return case
    moved = deepcopy(case)
    spec = moved["spec"]
    for step in moved["steps"]:
        step["shape"] = transform(step["shape"], arm)
    for region in spec["regions"]:

        def move(shape, values=case["values"]):
            return transform(resolve(shape, values), arm)

        region["shape"] = move(region["shape"])
        if "except" in region:
            region["except"] = list(map(move, region["except"]))
    a, b, c, d, e, f = spec["bounds"]
    if "coaxial_taper" in spec:
        taper = spec["coaxial_taper"]
        x, y = taper["center_mm"]
        taper["center_mm"] = [-y, x] if arm == "rotate_z90" else [x + 100, y]
    if "rectangular_pocket" in spec:
        pocket = spec["rectangular_pocket"]
        x, y = pocket["center_mm"]
        pocket["center_mm"] = [-y, x] if arm == "rotate_z90" else [x + 100, y]
        if arm == "rotate_z90":
            pocket["angle_deg"] = (pocket["angle_deg"] + 90) % 180
    if arm == "rotate_z90":
        spec["bounds"] = [-e, a, c, -b, d, f]
        if "openings" in spec:
            sides = {"xmin": "ymin", "xmax": "ymax", "ymin": "xmax", "ymax": "xmin"}
            spec["openings"] = {sides.get(k, k): v for k, v in spec["openings"].items()}
    else:
        spec["bounds"] = [a + 100, b, c, d + 100, e, f]
    requirements(spec, moved["values"])
    return moved


def observe(case, size, arm, row):
    if (
        row["experiment"] != {**experiment(size, True), "seed": ARMS[arm]}
        or row["eligibility"] != eligibility(row)
        or any(row[k] != case[k] for k in ("parent", "child", "contract", "id"))
    ):
        raise ValueError("replicate identity or decision mismatch")
    mesh = row.get("mesh") or {}
    audit = mesh.get("audit", {})
    if row["mesh_outcome"] == "measured" and (
        not row.get("mesh_sha256") or not audit.get("containment")
    ):
        raise ValueError("missing mesh evidence")
    facts = row.get("facts")
    canonical = None
    if facts and facts["solids"] == 1:
        center = np.array(facts["center_mm"])
        inertia = np.reshape(facts["inertia_mm5"], (3, 3))
        if arm == "translate_x100":
            center = center - [100, 0, 0]
        if arm == "rotate_z90":
            center = ROTATION.T @ center
            inertia = ROTATION.T @ inertia @ ROTATION
        canonical = {
            "center": center.tolist(),
            "inertia": inertia.ravel().tolist(),
            **{
                k: facts[k]
                for k in ("volume_mm3", "area_mm2", "shells", "boundary_euler")
            },
        }
    return {
        "arm": arm,
        "pocket": row.get("checks", {}).get("rectangular_pocket"),
        "taper": row.get("checks", {}).get("coaxial_taper"),
        "patches": audit.get("containment", {}).get("rectangular_pocket"),
        "cad": row["status"],
        "geometry": canonical,
        "stage": row["mesh_outcome"],
        "eligibility": row["eligibility"],
        "elements": mesh.get("elements"),
        "mesh_sha256": row.get("mesh_sha256"),
        "step_sha256": row.get("step_sha256"),
        "global": audit.get("status"),
        "local": audit.get("local", {}).get("status"),
        "containment": audit.get("containment", {}).get("status"),
        "error": (row.get("error") or {}).get("stage"),
    }


def equivalent(a, b):
    if not a or not b:
        return False
    scale = max(map(abs, a["inertia"]))
    return (
        all(a[k] == b[k] for k in ("shells", "boundary_euler"))
        and all(
            math.isclose(a[k], b[k], rel_tol=1e-7, abs_tol=1e-6)
            for k in ("area_mm2", "volume_mm3")
        )
        and math.dist(a["center"], b["center"]) <= 1e-5
        and max(abs(x - y) for x, y in zip(a["inertia"], b["inertia"], strict=True))
        <= max(1e-8, scale * 1e-7)
    )


def decision(trials):
    if [t["arm"] for t in trials] != list(ARMS):
        raise ValueError("incomplete or duplicated replication panel")
    baseline = trials[0]
    if any(
        not equivalent(baseline["geometry"], t["geometry"])
        or t["cad"] != baseline["cad"]
        for t in trials
    ):
        return "cad_unverified"
    if baseline["cad"] == "fail":
        return "cad_rejected"
    if any(
        t["cad"] != "pass" or t["stage"] != "measured" or t["error"] for t in trials
    ):
        return "unverified"
    if len({t["eligibility"] for t in trials}) > 1:
        return "placement_or_seed_sensitive"
    if all(
        t["eligibility"] == "screened"
        and t["global"] == "pass"
        and t["local"] == "no_witness"
        and t["containment"] == "pass"
        and t["mesh_sha256"]
        and t["step_sha256"]
        and t["elements"] > 0
        for t in trials
    ):
        return "replicated_screen"
    return (
        "review" if all(t["eligibility"] == "review" for t in trials) else "unverified"
    )


def summarize(panels):
    changes = {}
    for i, arm in enumerate(ARMS):
        if not i:
            continue
        pairs = [(r["trials"][0], r["trials"][i]) for r in panels]
        both = [(a, b) for a, b in pairs if a["stage"] == b["stage"] == "measured"]
        changes[arm] = {
            "measured_pairs": len(both),
            "count_changes": sum(a["elements"] != b["elements"] for a, b in both),
            "mesh_byte_changes": sum(
                a["mesh_sha256"] != b["mesh_sha256"] for a, b in both
            ),
            "cad_changes": sum(a["cad"] != b["cad"] for a, b in pairs),
            "stage_changes": sum(a["stage"] != b["stage"] for a, b in pairs),
            "flips": [
                [r["case"], r["size_mm"], a["eligibility"], b["eligibility"]]
                for r, (a, b) in zip(panels, pairs, strict=True)
                if a["eligibility"] != b["eligibility"]
            ],
        }
    return {
        "cases_by_size": len(panels),
        "attempts": len(panels) * len(ARMS),
        "changes": changes,
        "baseline": dict(Counter(r["trials"][0]["eligibility"] for r in panels)),
        "panel": dict(Counter(decision(r["trials"]) for r in panels)),
    }


def population():
    for folder in ("studio", "pilot"):
        for path in sorted((ROOT / folder).glob("*.json")):
            doc = loads(path.read_bytes())
            qualify(doc)
            yield from variants(doc)


def run(root, workers):
    return run_cases(root, workers, list(population()), SIZES)


def run_cases(root, workers, cases, sizes):
    """Run a predeclared grid without making it eligible for the pinned export."""
    if (
        not cases
        or len({c["id"] for c in cases}) != len(cases)
        or not sizes
        or len(set(sizes)) != len(sizes)
    ):
        raise ValueError("empty or duplicate placement grid")
    if any(type(h) not in (int, float) or not 0.1 <= h <= 100 for h in sizes):
        raise ValueError("invalid placement mesh size")
    root.mkdir(parents=True, exist_ok=False)
    plan = {
        "arms": list(ARMS.items()),
        "sizes_mm": sizes,
        "population": key(cases),
        "gmsh": gmsh.__version__,
        "source": {
            p.name: key(p.read_text())
            for p in [*(ROOT / "forge").glob("*.py"), ROOT / "generate.py"]
        },
    }
    write(root / "plan.json", plan)
    jobs = [(case, h, arm) for h in sizes for case in cases for arm in ARMS]

    def trial(job):
        case, h, arm = job
        folder = root / str(h) / arm
        folder.mkdir(parents=True, exist_ok=True)
        row = attempt(placed(case, arm), folder, 60, h, True, seed=ARMS[arm])
        return observe(case, h, arm, row)

    panels = []
    with ThreadPoolExecutor(workers) as pool, (root / "panels.jsonl").open("x") as out:
        results = pool.map(trial, jobs)
        for case, h, _ in jobs[:: len(ARMS)]:
            trials = [next(results) for _ in ARMS]
            panel = {
                "case": case["id"],
                "parent": case["parent"],
                "child": case["child"],
                "contract": case["contract"],
                "size_mm": h,
                "trials": trials,
                "decision": decision(trials),
            }
            panels.append(panel)
            print(json.dumps(panel, allow_nan=False), file=out, flush=True)
    report = {**summarize(panels), "plan": key(plan), "evidence": key(panels)}
    write(root / "report.json", report)
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    args = p.parse_args()
    print(json.dumps(run(args.output, args.workers), indent=2))
