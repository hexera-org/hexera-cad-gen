"""Stress isolated edge finishes using independent rotated support functions."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad.session import measure
from ops.sketch_sweep import cases


def check(case):
    index, part, bounds, center, w, h, depth = case
    shape = part["shape"]
    normal = np.array(shape[5:8])
    hint = np.array(shape[8:11])
    u = hint - normal * (normal @ hint)
    u /= np.linalg.norm(u)
    v = np.cross(normal, u)
    r = min(w, h) / 5
    rounded = index % 2 == 0
    half = np.array(bounds[3:]) - center
    shrink = abs(u) + abs(v) - np.hypot(u, v) if rounded else np.minimum(abs(u), abs(v))
    half -= r * shrink
    expected_bounds = np.r_[center - half, center + half].tolist()
    finish = {
        "id": "finish",
        "op": "fillet" if rounded else "chamfer",
        "shape": ["edges", r, *normal.tolist(), 4],
    }
    with TemporaryDirectory() as tmp:
        row = measure([part, finish], expected_bounds, {"w": w, "h": h}, [], Path(tmp))
    facts = row.get("facts") or {}
    area = w * h - 4 * r * r * (1 - math.pi / 4 if rounded else 0.5)
    perimeter = 2 * (w + h) - 4 * r * (2 - (math.pi / 2 if rounded else math.sqrt(2)))
    if (
        row["status"] != "pass"
        or not math.isclose(facts["volume_mm3"], area * depth, rel_tol=1e-7)
        or not math.isclose(
            facts["area_mm2"], 2 * area + depth * perimeter, rel_tol=1e-7
        )
        or math.dist(facts["center_mm"], center) > 1e-6
        or math.dist(facts["bounds"], expected_bounds) > 1e-6
        or facts["faces"] != 10
        or facts["boundary_euler"] != 2
    ):
        return {
            "case": index,
            "status": row["status"],
            "checks": row["checks"],
            "error": row.get("finish_error"),
            "facts": facts,
            "bounds": expected_bounds,
        }
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=83015)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(check, cases(args.seed)))
    failures = [r for r in rows if r]
    print(
        json.dumps(
            {"seed": args.seed, "tested": len(rows), "unexpected": failures},
            allow_nan=False,
        )
    )
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
