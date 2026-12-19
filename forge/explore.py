"""Budgeted, coverage-directed search over authored parameter domains.

Run a proposed design at every requested resolution. Keep every observation,
including failed proposals; select parents from underrepresented outcome bins.
"""

import argparse
import math
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path

from designs import key

from .cases import variants
from .program import compile_steps
from .run import attempt, write
from .strict import loads


def proposal(doc, base, rng, history, seen):
    params = doc["parameters"]
    axes = sorted(k for k, v in params.items() if len(v) > 1)
    if not axes:
        raise ValueError("no adjustable parameter")
    counts = Counter(r["bin"] for r in history)
    # Uniform restarts keep surprising outcomes reachable. Do not use this
    # adaptively selected set as a prevalence estimate or a blind benchmark.
    for _ in range(100):
        if not history or rng.random() < 0.3:
            parent = base
            axis = rng.choice(axes)
            value = rng.uniform(min(params[axis]), max(params[axis]))
        else:
            entry = rng.choices(
                history, weights=[1 / counts[r["bin"]] for r in history]
            )[0]
            parent = entry["case"]
            axis = rng.choice(axes)
            low, high = min(params[axis]), max(params[axis])
            value = rng.gauss(parent["values"][axis], (high - low) / 6)
            if not low <= value <= high:
                continue
        values = {**parent["values"], axis: round(value, 6)}
        signature = tuple(values[k] for k in sorted(params))
        if signature in seen or not min(params[axis]) <= values[axis] <= max(
            params[axis]
        ):
            continue
        seen.add(signature)
        case = deepcopy(base)
        case.update(
            parent=parent["child"],
            child=key([base["family"], doc["program"], values]),
            id=f"trial_{len(history):04d}",
            values=values,
            kind="probe",
            steps=compile_steps(doc["program"], values),
        )
        return case, axis
    raise ValueError("parameter search exhausted without a distinct proposal")


def outcome(row):
    if row.get("error"):
        return row["mesh_outcome"]
    if row["status"] != "pass":
        return "cad_" + row["status"]
    if row["mesh_outcome"] != "measured":
        return row["mesh_outcome"]
    audit = row["mesh"]["audit"]
    return ":".join(
        [
            audit["status"],
            audit["local"]["status"],
            audit.get("containment", {}).get("status", "legacy"),
        ]
    )


def explore(doc, root, *, sizes=(3.0, 6.0, 15.0), budget=10, seed=1):
    if (
        not 1 <= budget <= 64
        or not 2 <= len(sizes) <= 5
        or len(set(sizes)) != len(sizes)
        or any(not 0.1 <= v <= 100 for v in sizes)
    ):
        raise ValueError("expected 1..64 proposals and 2..5 distinct resolutions")
    base = next(variants(doc))
    rng = random.Random(seed)
    history = []
    seen = {tuple(base["values"][k] for k in sorted(base["values"]))}
    root.mkdir(parents=True, exist_ok=False)
    write(
        root / "plan.json",
        {"document": doc, "seed": seed, "sizes_mm": sizes, "budget": budget},
    )
    bins = {}
    with ThreadPoolExecutor(len(sizes)) as pool:
        for i in range(budget + 1):
            if i == 0:
                case, axis = base, None
            else:
                case, axis = proposal(doc, base, rng, history, seen)
            work = root / str(i)
            work.mkdir()
            write(work / "case.json", case)
            jobs = [
                pool.submit(attempt, {**case, "id": f"size_{j}"}, work, 30, size, True)
                for j, size in enumerate(sizes)
            ]
            rows = [job.result() for job in jobs]
            write(work / "rows.json", rows)
            bucket = " | ".join(map(outcome, rows))
            entry = {"case": case, "axis": axis, "bin": bucket, "attempt": i}
            entry["measurements"] = [
                {
                    "size_mm": size,
                    "cad": r["status"],
                    "outcome": r["mesh_outcome"],
                    "elements": (r.get("mesh") or {}).get("elements"),
                    "local": (r.get("mesh") or {})
                    .get("audit", {})
                    .get("local", {})
                    .get("status"),
                    "bore_radii_mm": {
                        k: v["minimum_radius_mm"]
                        for k, v in (r.get("mesh") or {})
                        .get("audit", {})
                        .get("local", {})
                        .get("regions", {})
                        .items()
                        if "minimum_radius_mm" in v
                    },
                }
                for size, r in zip(sizes, rows, strict=True)
            ]
            history.append(entry)
            # Preserve the cheapest fully measured member in each behavioral
            # bin. A missing mesh is never a zero-cost winner.
            cost = (
                sum(r["mesh"]["elements"] for r in rows)
                if all(r["mesh_outcome"] == "measured" for r in rows)
                else None
            )
            entry["element_sum"] = cost
            if cost is not None and (
                bucket not in bins
                or (
                    cost is not None
                    and cost < (bins[bucket]["element_sum"] or math.inf)
                )
            ):
                bins[bucket] = {"attempt": i, "element_sum": cost}
            report = {
                "seed": seed,
                "sizes_mm": sizes,
                "attempts": len(history) * len(sizes),
                "bins": bins,
                "ledger": [
                    {k: v for k, v in trial.items() if k != "case"}
                    | {k: trial["case"][k] for k in ("parent", "child", "values")}
                    for trial in history
                ],
            }
            write(root / "search.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("design", type=Path)
    parser.add_argument("--budget", type=int, default=10)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    result = explore(
        loads(args.design.read_text()), args.output, budget=args.budget, seed=args.seed
    )
    print(
        result["attempts"],
        "measurements;",
        len(result["bins"]),
        "distinct outcome bins",
    )
