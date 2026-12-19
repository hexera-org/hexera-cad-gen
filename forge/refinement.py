"""Matched structural pilot refinement. No loads are inferred for arbitrary CAD."""

import argparse
import math
from pathlib import Path

import gmsh

from designs import ACTIONS, DESIGNS, plan
from generate import execute

from .mechanics import check_solution
from .run import write

LEVELS = (3.0, 2.0, 1.5)
EXTENDED = (*LEVELS, 1.2, 1.0, 0.85)


def classify(reference, edited):
    """Empirical sensitivity, not an extrapolation, CI or solver certification."""
    if len(reference) != len(edited) or len(reference) < 3:
        raise ValueError("need at least three matched levels")
    if any(x is None for x in reference + edited):
        return {"status": "not_measured", "delta": None}
    if any(
        type(x) not in (int, float) or not math.isfinite(x) or x <= 0
        for x in reference + edited
    ):
        raise ValueError("invalid compliance")
    delta = [y / x - 1 for x, y in zip(reference, edited, strict=True)]
    swing = max(delta) - min(delta)
    # Do not let correlated discretization errors cancel in the ratio alone.
    drift = (
        abs(reference[-1] - reference[-2]) + abs(edited[-1] - edited[-2])
    ) / reference[-1]
    reversal = min(delta) < 0 < max(delta)
    stable = not reversal and abs(delta[-1]) > max(swing, drift)
    return {
        "status": "stable_screen" if stable else "ambiguous",
        "delta": delta,
        "sign_reversal": reversal,
        "range": swing,
        "last_pair_drift": drift,
    }


def assess(rows, *, extended=False):
    levels = EXTENDED if extended else LEVELS
    expected = {
        (d.family, h, a): plan(d, a, h)
        for d in DESIGNS
        for h in levels
        for a in ACTIONS
    }
    results = {}
    for row in rows:
        k = (row["family"], row["setup"]["size"], row["action"]["op"])
        spec = expected.pop(k, None)
        if not spec or any(row.get(field) != value for field, value in spec.items()):
            raise ValueError("unpaired, duplicate or changed setup")
        if row["status"] == "ok":
            check_solution(row, require_moment=extended)
            results[k] = row["physics"]["compliance_nmm"]
        elif (
            row["status"] in ("geometry_error", "mesh_error", "physics_error")
            and row["error"]
            and row.get("physics") is None
        ):
            results[k] = None
        else:
            raise ValueError("unrecognized attempt")
    if expected:
        raise ValueError("incomplete attempt ledger")
    comparisons = []
    for d in DESIGNS:
        series = {a: [results[d.family, h, a] for h in levels] for a in ACTIONS}
        for a in ACTIONS:
            if a != "keep":
                comparisons.append(
                    {
                        "family": d.family,
                        "edit": a,
                        **classify(series["keep"], series[a]),
                    }
                )
                if extended:
                    comparisons[-1]["coarse"] = classify(
                        series["keep"][:3], series[a][:3]
                    )
                    comparisons[-1]["fine"] = classify(
                        series["keep"][-3:], series[a][-3:]
                    )
    return {"levels_mm": list(levels), "comparisons": comparisons}


def run(root, *, extended=False):
    levels = EXTENDED if extended else LEVELS
    jobs = [(d, a, h) for d in DESIGNS for h in levels for a in ACTIONS]
    root.mkdir(parents=True, exist_ok=False)
    write(root / "plan.json", [plan(*j) for j in jobs])
    rows = []
    gmsh.initialize([], readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        for job in jobs:
            row = execute(*job)
            rows.append(row)
            write(root / f"attempt-{len(rows):03d}.json", row)
    finally:
        gmsh.finalize()
    report = assess(rows, extended=extended)
    write(root / "report.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--extended", action="store_true", help="add a separate finer three-level study"
    )
    args = parser.parse_args()
    report = run(args.output, extended=args.extended)
    for item in report["comparisons"]:
        print(item["family"], item["edit"], item["status"], item["delta"])
    raise SystemExit(
        int(any(c["status"] == "not_measured" for c in report["comparisons"]))
    )
