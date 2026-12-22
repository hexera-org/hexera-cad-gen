"""Rotated guided lofts, independent section integration and hidden folds."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen import skin
from data_gen.cad.language import FeatureError, lower
from data_gen.cad.session import measure


def cases(seed):
    rng = np.random.default_rng(seed)
    for i in range(64):
        count = 2 + i % 4
        origin = rng.uniform(-60, 60, 3)
        frame = np.linalg.qr(rng.normal(size=(3, 3)))[0]
        shape = [
            "skin",
            *origin.tolist(),
            *frame[2].tolist(),
            *frame[0].tolist(),
            6,
            count,
            1,
            1,
            3,
            0,
            0,
            1,
        ]
        heights = np.cumsum(rng.uniform(16, 27, count))
        # Each row is a translated rectangle with a parabolic crown.
        # Interpolate only these five scalar dimensions for the oracle.
        dims = rng.uniform([-3, -3, 23, 14, 3], [3, 3, 35, 21, 8], size=(count, 5))
        for h, (x, y, w, b, c) in zip(heights, dims, strict=True):
            p = np.array(
                [[0, 0], [w, 0], [w, b], [2 * w / 3, b + c], [w / 3, b + c], [0, b]]
            ) + [x, y]
            shape.extend([float(h), *p.ravel().tolist()])
        # Vary the tangent to both handles together (axial derivative of crown).
        slope = float(rng.uniform(-0.15, 0.15))
        for k in (3, 4) if count < 5 else ():
            dx = (dims[1, 0] - dims[0, 0] + (5 - k) * (dims[1, 2] - dims[0, 2]) / 3) / (
                heights[1] - heights[0]
            )
            shape.extend([0, k, float(dx), slope])
        velocity = np.empty_like(dims)
        for j in range(count):
            idx = slice(max(0, j - 1), min(count, j + 2))
            x = heights[idx] - heights[j]
            velocity[j] = np.polynomial.polynomial.polyfit(x, dims[idx], len(x) - 1)[1]
        if count < 5:
            velocity[0, 4] = slope - velocity[0, 1] - velocity[0, 3]
        total = 0.0
        moment = np.zeros(3)
        # Integrate exact parabola area and first moments along Hermite spans.
        t, weights = np.polynomial.legendre.leggauss(8)
        t = (1 + t) / 2
        for j, dz in enumerate(np.diff(heights)):
            x, y, w, b, c = (
                np.outer(dims[j], 1 - 3 * t * t + 2 * t**3)
                + np.outer(dims[j + 1], 3 * t * t - 2 * t**3)
                + dz
                * (
                    np.outer(velocity[j], t * (1 - t) ** 2)
                    + np.outer(velocity[j + 1], t * t * (t - 1))
                )
            )
            area = w * (b + c / 2)
            weight = weights * dz / 2
            total += weight @ area
            moment += (
                np.array(
                    [
                        area * (x + w / 2),
                        area * y + w / 2 * (b * b + b * c + 0.3 * c * c),
                        area * (heights[j] + dz * t),
                    ]
                )
                @ weight
            )
        yield i, shape, float(total), origin + moment @ frame / total


def check(case):
    i, shape, total, center = case
    program = [{"id": "surface", "op": "add", "shape": shape}]
    props = skin.properties(shape)
    with TemporaryDirectory() as tmp:
        row = measure(program, props["bounds"], {}, [], Path(tmp))
    facts = row.get("facts") or {}
    if (
        row["status"] != "pass"
        or not math.isclose(total, facts["volume_mm3"], rel_tol=1e-8)
        or math.dist(center, facts["center_mm"]) > 1e-6
        or row["checks"]["wall_screen"]["spline_faces"] != 4 * (shape[11] - 1)
    ):
        return {"index": i, "shape": shape, "row": row}
    # Keep both stations but force the lower two guides through one
    # another between them. Neither endpoint outline is degenerate.
    bad = shape[:44] + [0, 0, 10, 0, 0, 1, -10, 0]
    bad[11] = 2
    try:
        lower([{**program[0], "shape": bad}], {})
    except FeatureError as exc:
        if exc.code == "skin_fold_or_unresolved_sector":
            return None
    return {"index": i, "fold": bad}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=83621)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=4) as pool:
        failures = [r for r in pool.map(check, cases(args.seed)) if r]
    print(
        json.dumps(
            {"seed": args.seed, "tested": 128, "unexpected": failures}, allow_nan=False
        )
    )
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
