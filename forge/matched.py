"""Paired CAD tasks: same parent and edit, different added interface requirement."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from .archive import check_evidence
from .branch_data import public
from .cases import variants
from .coverage_parts import LEVELS, population
from .invariants import qualify
from .recheck import step_payload
from .replication import ARMS, placed
from .run import attempt, write
from .strict import loads
from .transfer import load_panels

# Positive-X boxes mirrored to the other side of the unchanged centerline.
# The additional material/approach requirement clears the nominal feature
# but intersects a 4 mm shift towards it. Not a new independent geometry.
LIMITS = {
    "broach": [6, 6, 5, 2, 2, 4],
    "dog": [6, 1, 8, 2, 2, 3],
    "detent": [6, -9, 6, 2, 2, 2],
    "bumper": [6, 10, 5, 2, 2, 2],
    "race": [9, -1, 7, 2, 2, 1],
    "bead": [8, -1, 5, 2, 2, 1],
    "funnel": [6, 0, 10, 2, 2, 2],
    "stud": [6, -1, 6, 2, 2, 2],
}


def tasks():
    for doc, _ in population():
        for side in (-1, 1):
            design = deepcopy(doc)
            shape = LIMITS[doc["family"]].copy()
            if side < 0:
                shape[0] = -shape[0] - shape[3]
            expect = "material" if doc["program"][-2]["op"] == "cut" else "void"
            design["spec"]["regions"].append(
                {"id": "interface", "expect": expect, "shape": ["box", *shape]}
            )
            grid = [
                c
                for c in variants(design)
                if c["kind"] in ("nominal", "probe") and c["values"]["angle"] == 0
            ]
            yield design, side, grid


def run(harvest, dataset, root, workers):
    panels = load_panels(dataset)
    original = {
        (c["child"], t["arm"]): t
        for _, cases in population()
        for c in cases
        for t in panels[c["child"], c["contract"], LEVELS[0]]["trials"]
    }
    work = list(tasks())
    root.mkdir(parents=True, exist_ok=False)
    write(root / "plan.json", [d for d, _, _ in work])
    for doc, _, _ in work:
        qualify(doc)

    def measure(job):
        c, side, arm = job
        folder = root / str(side) / arm
        folder.mkdir(parents=True, exist_ok=True)
        moved = placed(c, arm)
        row = attempt(moved, folder, 60)
        check_evidence(moved, row, None, 6)
        prior = original[c["child"], arm]
        path = folder / c["id"] / "part.step"
        source = (
            harvest / "placements" / str(LEVELS[0]) / arm / c["id"] / "part.step"
        ).read_bytes()
        if sha256(source).hexdigest() != prior["step_sha256"] or step_payload(
            path.read_bytes()
        ) != step_payload(source):
            raise ValueError("unexpected geometry")
        check = row["checks"]["region:interface"]
        return {
            "child": c["child"],
            "contract": c["contract"],
            "arm": arm,
            "original_step": prior["step_sha256"],
            "cad": row["status"],
            "interface": check,
        }

    jobs = [(c, side, arm) for _, side, cs in work for c in cs for arm in ARMS]
    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(measure, jobs))
    write(root / "measurements.json", results)


def derive(dataset, results):
    graphs = loads((dataset / "graphs.json").read_bytes())
    panels = load_panels(dataset)
    prior = {
        (p["child"], t["arm"]): t
        for p in panels.values()
        if p["size_mm"] == LEVELS[0]
        for t in p["trials"]
    }
    jobs = [(c, side, arm) for _, side, cs in tasks() for c in cs for arm in ARMS]
    records = {}
    for (c, side, arm), r in zip(jobs, results, strict=True):
        old = prior[c["child"], arm]
        expected = "fail" if c["values"]["x"] * side > 0 else "pass"
        check = r["interface"]
        if (
            r["original_step"] != old["step_sha256"]
            or r["child"] != c["child"]
            or r["contract"] != c["contract"]
            or r["arm"] != arm
            or r["cad"] != expected
            or check["status"] != expected
            or not 0 <= check["violation_mm3"] <= check["fixture_mm3"] * (1 + 1e-8)
            or (check["violation_mm3"] == 0) != (expected == "pass")
        ):
            raise ValueError("inconsistent matched result")
        if arm == "baseline":
            records[c["child"], side] = r
    rows = []
    for doc, side, cs in tasks():
        parent = cs[0]
        for c in cs[1:]:
            x = public(parent, c, graphs[parent["child"]], None, LEVELS[0])
            del x["mesher"]
            r = records[c["child"], side]
            rows.append(
                (
                    x,
                    {"cad": r["cad"], "violation_mm3": r["interface"]["violation_mm3"]},
                    {
                        "family": doc["family"],
                        "feature_group": doc["program"][-2]["shape"][0],
                        "parent": parent["child"],
                        "child": c["child"],
                        "contract": c["contract"],
                    },
                )
            )
    return rows


def export(dataset, work, output):
    results = loads((work / "measurements.json").read_bytes())
    rows = derive(dataset, results)
    output.mkdir(parents=True, exist_ok=False)
    write(output / "measurements.json", results)
    for name, table in zip(
        ("inputs", "outcomes", "lineage"), zip(*rows, strict=True), strict=True
    ):
        (output / (name + ".jsonl")).write_text(
            "".join(
                json.dumps(r, allow_nan=False, sort_keys=True) + "\n" for r in table
            )
        )
    write(
        output / "sha256.json",
        {p.name: sha256(p.read_bytes()).hexdigest() for p in output.iterdir()},
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("harvest", type=Path)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=6)
    args = parser.parse_args()
    run(args.harvest, args.dataset, args.work, args.workers)
    export(args.dataset, args.work, args.dataset / "matched")
