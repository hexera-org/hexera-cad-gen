"""Paired metamorphic checks: equivalent construction histories and negative controls."""

import argparse
import math
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from functools import partial
from pathlib import Path

import gmsh

from designs import key

from .cases import variants
from .program import volume
from .run import attempt, write
from .stress import BRIEFS
from .strict import loads

# These pairs commute only in these authored programs. A shifted bore is a
# negative control; it must fail even when global metrics match.
WITNESSES = {
    "clevis": (("left", "right"), "pin", "region:pin"),
    "flange": (("east", "south"), "east", "region:east"),
    "manifold": (("main", "branch"), "main", "region:main"),
}


def interventions(parent):
    (left, right), tool, target = WITNESSES[parent["family"]]
    for change in ("original", "swap", "extend", "offset"):
        case = deepcopy(parent)
        steps = case["steps"]
        ids = [s["id"] for s in steps]
        shape = steps[ids.index(tool)]["shape"]
        axis = "xyz".index(shape[0])
        if change == "swap":
            i, j = ids.index(left), ids.index(right)
            steps[i], steps[j] = steps[j], steps[i]
        elif change == "extend":
            shape[axis + 1] -= 1
            shape[4] += 2
        elif change == "offset":
            shape[2 if axis == 0 else 1] += 0.35
        case.update(
            id=change,
            kind="mutant" if change == "offset" else "control",
            target=target if change == "offset" else None,
            parent=parent["child"],
            child=parent["child"]
            if change == "original"
            else key([parent["child"], steps]),
        )
        yield case


def difference(left, right):
    """Separate STEP imports. Use both directed cuts; zero mass alone is insufficient."""
    gmsh.clear()
    gmsh.model.add("compare")
    occ = gmsh.model.occ
    a, b = [occ.importShapes(str(p), format="step") for p in (left, right)]
    if len(a) != 1 or len(b) != 1 or a[0][0] != 3 or b[0][0] != 3:
        raise ValueError("expected two single solids")

    def residual(x, y):
        parts, _ = occ.cut(occ.copy(x), occ.copy(y))
        masses = [volume([part]) for part in parts]
        if not all(math.isfinite(v) and v > 0 for v in masses):
            raise ValueError("invalid Boolean residual")
        return math.fsum(masses)

    lost, added = residual(a, b), residual(b, a)
    relative = (lost + added) / volume(a)
    if not math.isfinite(relative) or relative < 0:
        raise ValueError("invalid difference volume")
    return {"lost_mm3": lost, "added_mm3": added, "relative_difference": relative}


def compare(folder):
    gmsh.initialize([], readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        results = {
            op: difference(folder / "original" / "part.step", folder / op / "part.step")
            for op in ("swap", "extend", "offset")
        }
        write(folder / "differences.json", results)
    finally:
        gmsh.finalize()


def run_parent(parent, root):
    directory = root / parent["id"]
    directory.mkdir()
    cases = list(interventions(parent))
    write(directory / "plan.json", cases)
    rows = {case["id"]: attempt(case, directory, 30, 3.0) for case in cases}
    write(directory / "rows.json", rows)
    result = {
        "id": parent["id"],
        "passed": False,
        "elements": {k: (r.get("mesh") or {}).get("elements") for k, r in rows.items()},
    }
    for name, r in rows.items():
        if r.get("error") or r["status"] == "unverified":
            return {**result, "reason": name + ": inconclusive"}
        if name == "offset":
            if r["status"] != "fail" or r["checks"][r["target"]]["status"] != "fail":
                return {**result, "reason": "missed offset"}
        elif (
            r["status"] != "pass"
            or not r.get("mesh")
            or r["mesh"]["audit"]["status"] != "pass"
        ):
            return {**result, "reason": name + ": failed equivalent control"}
    try:
        with (directory / "compare.log").open("w") as log:
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "forge.equivalence",
                    str(directory.resolve()),
                    "--compare",
                ],
                cwd=Path(__file__).resolve().parents[1],
                check=True,
                timeout=30,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        diffs = loads((directory / "differences.json").read_text())
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        return {**result, "reason": f"comparison unavailable: {type(exc).__name__}"}
    result["differences"] = diffs
    result["passed"] = set(diffs) == {"swap", "extend", "offset"} and all(
        (v["relative_difference"] > 1e-7) == (k == "offset") for k, v in diffs.items()
    )
    if result["passed"]:
        counts = [result["elements"][name] for name in ("original", "swap", "extend")]
        result["relative_count_spread"] = (max(counts) - min(counts)) / counts[0]
    return result


def run(root, workers=2, all_probes=False):
    if not 1 <= workers <= 16:
        raise ValueError("expected 1..16 workers")
    root.mkdir(parents=True, exist_ok=False)
    parents = [
        c
        for family in WITNESSES
        for c in variants(loads((BRIEFS / (family + ".json")).read_text()))
        if c["kind"] == "nominal" or (all_probes and c["kind"] == "probe")
    ]
    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(partial(run_parent, root=root), parents))
    report = {
        "size_mm": 3.0,
        "groups": results,
        "passed": bool(results) and all(r["passed"] for r in results),
    }
    write(root / "report.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--all-probes", action="store_true")
    parser.add_argument("--compare", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.compare:
        compare(args.output)
    else:
        report = run(args.output, args.workers, args.all_probes)
        print(f"{len(report['groups'])} groups; passed={report['passed']}")
        raise SystemExit(int(not report["passed"]))
