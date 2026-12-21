"""Offline stress sweep: independently rotated frames and closed-form cuboids."""

import argparse
import json
import math
import random
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad.session import measure


def cases(seed):
    rng = random.Random(seed)
    for i in range(64):
        a, b, c = (rng.uniform(-math.pi, math.pi) for _ in range(3))
        sa, sb, sc = map(math.sin, (a, b, c))
        ca, cb, cc = map(math.cos, (a, b, c))
        # Reference frame from three elementary rotations, not the CAD builder.
        rotation = (
            np.array([[ca, -sa, 0], [sa, ca, 0], [0, 0, 1]])
            @ np.array([[cb, 0, sb], [0, 1, 0], [-sb, 0, cb]])
            @ np.array([[1, 0, 0], [0, cc, -sc], [0, sc, cc]])
        )
        center = np.array([rng.uniform(-100, 100) for _ in range(3)])
        w, h, d = (rng.uniform(2, 40) for _ in range(3))
        half = abs(rotation) @ np.array([w, h, d]) / 2
        u, _, normal = rotation.T
        origin = center - normal * d / 2
        hint = u + rng.uniform(-3, 3) * normal
        shape = [
            "profile3d",
            *origin.tolist(),
            d,
            *normal.tolist(),
            *hint.tolist(),
            4,
            -4,
            -4,
            4,
            -4,
            4,
            4,
            -4,
            4,
        ]
        rules = [
            ["mirror_u", 0, 1, 0],
            ["mirror_v", 1, 2, 0],
            ["horizontal", 2, 3],
            ["vertical", 3, 0],
            ["length", 0, 1, "$w"],
            ["length", 1, 2, "$h"],
        ]
        yield (
            i,
            {"id": "stock", "op": "add", "shape": shape, "constraints": rules},
            np.r_[center - half, center + half].tolist(),
            center,
            w,
            h,
            d,
        )


def check(case):
    i, step, bounds, center, w, h, d = case
    with TemporaryDirectory() as tmp:
        result = measure([step], bounds, {"w": w, "h": h}, [], Path(tmp))
    facts = result.get("facts") or {}
    if (
        result["status"] != "pass"
        or not math.isclose(facts["volume_mm3"], w * h * d, rel_tol=1e-8)
        or not math.isclose(
            facts["area_mm2"], 2 * (w * h + w * d + h * d), rel_tol=1e-8
        )
        or math.dist(facts["center_mm"], center) > 1e-6
        or math.dist(facts["bounds"], bounds) > 1e-6
        or facts["faces"] != 6
        or facts["boundary_euler"] != 2
    ):
        return {
            "case": i,
            "status": result["status"],
            "actual": facts,
            "expected_bounds": bounds,
        }
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=47831)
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
