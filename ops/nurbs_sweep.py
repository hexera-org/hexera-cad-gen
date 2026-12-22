"""Rotated rational lofts, exact ellipses and direct B-spline evaluation."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen import nurbs
from data_gen.cad import radii
from data_gen.cad.language import FeatureError, lower
from data_gen.cad.session import measure


def direct(p, weights, knots, degree, t):
    """Cox-de Boor recurrence on unrefined knots, independent of insertion."""
    knots = np.array([0.0] * (degree + 1) + list(knots) + [1.0] * (degree + 1))
    b = ((knots[:-1] <= t[:, None]) & (t[:, None] < knots[1:])).astype(float)
    for d in range(1, degree + 1):
        c = np.zeros((len(t), b.shape[1] - 1))
        for i in range(c.shape[1]):
            if knots[i + d] > knots[i]:
                c[:, i] += (t - knots[i]) / (knots[i + d] - knots[i]) * b[:, i]
            if knots[i + 1 + d] > knots[i + 1]:
                c[:, i] += (
                    (knots[i + 1 + d] - t)
                    / (knots[i + 1 + d] - knots[i + 1])
                    * b[:, i + 1]
                )
        b = c
    b *= np.r_[weights, weights[0]]
    return b @ np.vstack((p, p[0])) / b.sum(axis=1, keepdims=True)


def cases(seed):
    rng = np.random.default_rng(seed)
    for i in range(64):
        f = np.linalg.qr(rng.normal(size=(3, 3)))[0]
        origin = rng.uniform(-40, 40, 3)
        degree = 2 if i % 2 == 0 else 3
        count = 1 + (i // 2) % 3
        knots = (
            [0.25, 0.25, 0.5, 0.5, 0.75, 0.75]
            if degree == 2
            else (np.arange(1, 6) / 6 + rng.uniform(-0.04, 0.04, 5)).tolist()
        )
        weights = (
            [1, math.sqrt(0.5)] * 4
            if degree == 2
            else rng.uniform(0.92, 1.08, 8).tolist()
        )
        shape = [
            "nurbs",
            *origin.tolist(),
            *f[2].tolist(),
            *f[0].tolist(),
            degree,
            8,
            count,
            *knots,
            *weights,
        ]
        loop = np.array(
            [[1, 0], [1, 1], [0, 1], [-1, 1], [-1, 0], [-1, -1], [0, -1], [1, -1]]
        )
        rows = []
        for j in range(count):
            a, b = rng.uniform(12, 17), rng.uniform(9, 12)
            xy = rng.uniform(-2, 2, 2)
            height = float(20 * (j + 1) + rng.uniform(-2, 2))
            row = xy + loop * [a, b]
            shape.extend([height, *row.ravel().tolist()])
            rows.append((height, a, b, xy, row))
        yield i, shape, knots, weights, rows


def check(case):
    i, shape, knots, weights, rows = case
    program = [{"op": "add", "id": "surface", "shape": shape}]
    item = nurbs.parse(shape)
    props = nurbs.properties(shape)
    t = np.linspace(0.01, 0.99, 13)
    for j, (_, a, b, _, row) in enumerate(rows):
        for p, lo, hi in zip(
            item.sections[j], item.breaks[:-1], item.breaks[1:], strict=True
        ):
            want = direct(row, weights, knots, shape[10], lo + (hi - lo) * t)
            if not np.allclose(want, nurbs._jets(p, t)[0], rtol=0, atol=1e-10):
                return {"index": i, "error": "knot insertion"}
        if shape[10] == 2 and not math.isclose(
            math.pi * a * b, props["section_areas_mm2"][j], rel_tol=1e-10
        ):
            return {"index": i, "error": "ellipse area"}
    with TemporaryDirectory() as tmp:
        result = measure(program, props["bounds"], {}, [], Path(tmp))
    if result["status"] != "pass":
        return {"index": i, "shape": shape, "result": result}
    # Each extruded ellipse has exact minimum radius b²/a. For the other
    # profiles a sampled maximum supplies a definite violation threshold.
    if shape[10] == 2 and shape[12] == 1:
        radius = rows[0][2] ** 2 / rows[0][1]
        if radii.screen(program, 0.98 * radius)["status"] != "pass":
            return {"index": i, "error": "ellipse radius"}
    else:
        radius = (
            1 / result["checks"]["loft_geometry"]["sampled_max_abs_curvature_per_mm"]
        )
    if radii.screen(program, 1.1 * radius)["status"] != "fail":
        return {"index": i, "error": "radius violation"}
    # Both station rows wind once, but the interpolation collapses at 1/4.
    bad = shape[: 13 + 16 - shape[10]]
    bad[12] = 2
    row = rows[0][-1].ravel()
    bad.extend([0, *row.tolist(), 25, *(-3 * row).tolist()])
    try:
        lower([{**program[0], "shape": bad}], {})
    except FeatureError as exc:
        if exc.code == "nurbs_fold_or_unresolved_sector":
            return None
    return {"index": i, "fold": bad}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=81737)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=4) as pool:
        failures = [row for row in pool.map(check, cases(args.seed)) if row]
    print(
        json.dumps(
            {"seed": args.seed, "tested": 192, "unexpected": failures}, allow_nan=False
        )
    )
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
