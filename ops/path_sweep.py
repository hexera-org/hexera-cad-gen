"""Rotate routed bars and tubes, checking STEP against known section integrals."""

import argparse
import json
import math
import random
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad.session import measure
from data_gen.sweep import properties


def cases(seed):
    rng = random.Random(seed)
    for i in range(64):
        axes, _ = np.linalg.qr(
            np.array([rng.uniform(-1, 1) for _ in range(9)]).reshape((3, 3))
        )
        u, v, w = axes
        angle = rng.uniform(0.4, 2.2)
        a = math.cos(angle) * u + math.sin(angle) * v
        b = w if i % 4 < 2 else -w
        outer = rng.uniform(2, 4)
        inner = 0 if i % 2 else outer - rng.uniform(0.8, 1.5)
        r1, r2 = rng.uniform(7, 11), rng.uniform(7, 11)
        start = np.array([rng.uniform(-80, 80) for _ in range(3)])
        first = start + 35 * u
        second = first + 45 * a
        end = second + 30 * b
        shape = [
            "sweep",
            *start.tolist(),
            outer,
            inner,
            *first.tolist(),
            r1,
            *second.tolist(),
            r2,
            *end.tolist(),
        ]
        length = (
            110 - 2 * (r1 * math.tan(angle / 2) + r2) + r1 * angle + math.pi * r2 / 2
        )
        # Independent sampled support oracle. Include the two flat caps and
        # both elbows. Straight-run extrema are at their ends.
        t = np.linspace(0, angle, 8193)[:, None]
        q = np.linspace(0, math.pi / 2, 8193)[:, None]
        p1 = first - r1 * math.tan(angle / 2) * u
        p2 = second - r2 * a
        centers = np.vstack(
            (
                start,
                p1 + r1 * (np.sin(t) * u + (1 - np.cos(t)) * v),
                p2 + r2 * (np.sin(q) * a + (1 - np.cos(q)) * b),
                end,
            )
        )
        tangents = np.vstack(
            (u, np.cos(t) * u + np.sin(t) * v, np.cos(q) * a + np.sin(q) * b, b)
        )
        support = outer * np.sqrt(np.maximum(0, 1 - tangents**2))
        bounds = np.r_[
            (centers - support).min(axis=0), (centers + support).max(axis=0)
        ].tolist()
        yield i, shape, length, bounds


def check(case):
    index, shape, length, bounds = case
    outer, inner = shape[4:6]
    area = math.pi * (outer**2 - inner**2)
    with TemporaryDirectory() as tmp:
        result = measure(
            [{"id": "route", "op": "add", "shape": shape}], bounds, {}, [], Path(tmp)
        )
    facts = result.get("facts") or {}
    if (
        result["status"] != "pass"
        or facts["boundary_euler"] != (0 if inner else 2)
        or not math.isclose(facts["volume_mm3"], area * length, rel_tol=1e-7)
        or not math.isclose(
            facts["area_mm2"],
            2 * area + 2 * math.pi * (inner + outer) * length,
            rel_tol=1e-7,
        )
        or math.dist(bounds, facts["bounds"]) > 1e-6
    ):
        return {
            "index": index,
            "shape": shape,
            "expected_bounds": bounds,
            "result": result,
        }
    return None


def clearance_cases(seed):
    """End disk approaching the first run on rigidly rotated return paths."""
    rng = np.random.default_rng(seed)
    for i in range(64):
        u, v, _ = np.linalg.qr(rng.normal(size=(3, 3)))[0]
        origin = rng.uniform(-20, 20, size=3)
        r = float(rng.uniform(1.5, 3.5))
        gap = (-0.3, 0, 0.0005, 0.1)[i % 4]
        turns = (origin + 40 * u, origin + 40 * (u + v), origin + 40 * v)
        end = origin + (r + gap) * v
        yield (
            i,
            [
                "sweep",
                *origin.tolist(),
                r,
                r - 1,
                *(x for p in turns for x in [*p.tolist(), 6]),
                *end.tolist(),
            ],
            gap,
        )


def check_clearance(case):
    index, shape, gap = case
    bounds = properties(shape)["bounds"]
    with TemporaryDirectory() as tmp:
        row = measure(
            [{"id": "route", "op": "add", "shape": shape}], bounds, {}, [], Path(tmp)
        )
    if gap < 0.001:
        code = "sweep_insufficient_clearance" if gap > 0 else "sweep_self_contact"
        if row["status"] == "unverified" and row.get("sweep_error", {}).get(code):
            return None
    elif row["status"] == "pass":
        return None
    return {"index": index, "gap_mm": gap, "shape": shape, "result": row}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=62311)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(check, cases(args.seed)))
        results.extend(pool.map(check_clearance, clearance_cases(args.seed)))
    failures = [r for r in results if r]
    print(
        json.dumps(
            {"seed": args.seed, "tested": len(results), "unexpected": failures},
            allow_nan=False,
        )
    )
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
