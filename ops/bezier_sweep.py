"""Seeded cubic extrusions and turns, with independent integration and negative controls."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen import bezier
from data_gen.cad import cubics
from data_gen.cad.language import FeatureError, lower
from data_gen.cad.session import measure


def cases(seed):
    rng = np.random.default_rng(seed)
    t, w = np.polynomial.legendre.leggauss(64)
    t = (t + 1) / 2
    w /= 2
    u = 1 - t
    for i in range(64):
        rotated = i % 4 != 0
        origin = rng.uniform(-80, 80, 3)
        frame = np.linalg.qr(rng.normal(size=(3, 3)))[0]
        depth = float(rng.uniform(4, 14))
        left = float(rng.uniform(4, 13))
        width = float(rng.uniform(20, 45))
        right = left + width
        height = float(rng.uniform(18, 30))
        p = np.array(
            [
                [right, height],
                [right - rng.uniform(0.21, 0.38) * width, height + rng.uniform(-8, 12)],
                [left + rng.uniform(0.21, 0.38) * width, height + rng.uniform(4, 12)],
                [left, height],
            ]
        )
        # Independent Bernstein integration under a monotonic x(t).
        x, y = p.T @ np.array([u**3, 3 * u * u * t, 3 * u * t * t, t**3])
        dx, dy = 3 * np.diff(p, axis=0).T @ np.array([u * u, 2 * t * u, t * t])
        speed = np.hypot(dx, dy)
        strips = -w * y * dx
        area = strips.sum()
        shape = (
            [
                "bezier3d",
                *origin.tolist(),
                depth,
                *frame[2].tolist(),
                *frame[0].tolist(),
            ]
            if rotated
            else ["bezierturn", *origin.tolist(), 360]
        )
        shape.extend(
            [
                6,
                left,
                0,
                1,
                right,
                0,
                1,
                *p[0].tolist(),
                3,
                *p[1].tolist(),
                0,
                *p[2].tolist(),
                0,
                *p[3].tolist(),
                1,
            ]
        )
        if rotated:
            volume = area * depth
            center = (
                origin
                + np.array([strips @ x / area, strips @ y / (2 * area), depth / 2])
                @ frame
            )
            surface = 2 * area + depth * (width + 2 * height + w @ speed)
        else:
            volume = math.tau * (strips @ x)
            center = origin + [0, 0, (strips @ (x * y)) / (2 * (strips @ x))]
            surface = math.tau * (
                (left + right) * (height + width / 2) + w @ (x * speed)
            )
        yield i, shape, float(volume), center, float(surface)


def check(case):
    i, shape, volume, center, surface = case
    program = [{"op": "add", "id": "body", "shape": shape}]
    metrics = bezier.properties(shape)
    bounds = metrics["bounds"]
    with TemporaryDirectory() as tmp:
        row = measure(program, bounds, {}, [], Path(tmp))
    facts = row.get("facts") or {}
    if (
        row["status"] != "pass"
        or not math.isclose(facts["volume_mm3"], volume, rel_tol=1e-8)
        or not math.isclose(facts["area_mm2"], surface, rel_tol=1e-7)
        or math.dist(facts["center_mm"], center) > 1e-6
        or row["checks"]["wall_screen"]["other_faces"] != 0
    ):
        return {"index": i, "shape": shape, "result": row}
    # Compare continuous bounds on the imported edge with an independent
    # stationary-root estimate on the original polynomial.
    controls = row["checks"]["bezier_geometry"]["controls_mm"][0]
    radius = 1 / metrics["peak_curvatures_per_mm"][0]
    for factor, expected in ((0.98, "pass"), (1.02, "fail")):
        if cubics.radius_check(controls, factor * radius) != expected:
            return {"index": i, "shape": shape, "radius_mm": radius, "factor": factor}
    # Negative controls: vanishing start handle, interior stationary point
    # and a cubic with a transverse self-crossing, away from the other edges.
    a, h = shape[-12:-10]
    b = shape[-3]
    for r in (a, b, b - (a - b) / 2):
        bad = shape.copy()
        bad[-9:-4] = [r, h if r == a else h + 12, 0, a + b - r, h + 12]
        try:
            lower([{**program[0], "shape": bad}], {})
        except FeatureError:
            continue
        return {"index": i, "accepted": bad}
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=71423)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(check, cases(args.seed)))
    failures = [r for r in rows if r]
    print(
        json.dumps(
            {"seed": args.seed, "tested": 6 * len(rows), "unexpected": failures},
            allow_nan=False,
        )
    )
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
