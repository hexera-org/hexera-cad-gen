"""Seeded, rigidly rotated ruled lofts and between-station fold controls."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad.language import FeatureError, lower
from data_gen.cad.session import measure


def cases(seed):
    rng = np.random.default_rng(seed)
    for i in range(64):
        frame = np.linalg.qr(rng.normal(size=(3, 3)))[0]
        origin = rng.uniform(-50, 50, size=3)
        count = 2 + i % 4
        n = int(rng.integers(3, min(12, (75 // count - 1) // 2) + 1))
        shape = ["loft", *origin.tolist(), *frame[2].tolist(), *frame[0].tolist(), n]
        theta = math.tau * np.arange(n) / n
        sections = []
        step = float(rng.uniform(15, 25))
        for j in range(count):
            # Independent affine maps of a regular polygon. Vary translation,
            # aspect, skew and twist at each station; no template dimensions.
            angle = theta + rng.uniform(-0.2, 0.2)
            xy = np.stack((np.cos(angle), np.sin(angle)), axis=1) @ np.array(
                [[rng.uniform(8, 14), rng.uniform(-2, 2)], [0, rng.uniform(8, 14)]]
            )
            xy += rng.uniform(-4, 4, size=2)
            sections.append(xy)
            shape.extend([step * j, *xy.ravel().tolist()])
        world = np.array(
            [
                origin + p @ frame[:2] + step * j * frame[2]
                for j, p in enumerate(sections)
            ]
        )
        points = world.reshape(-1, 3)
        bounds = np.r_[points.min(axis=0), points.max(axis=0)].tolist()
        # Independent integration: 2-point Gauss along the axis, fan of
        # triangles about the arithmetic mean for the sectional area.
        volume = 0.0
        moment = np.zeros(3)
        for j in range(count - 1):
            for t in (0.5 - 1 / math.sqrt(12), 0.5 + 1 / math.sqrt(12)):
                p = world[j] * (1 - t) + world[j + 1] * t
                center = p.mean(axis=0)
                q = np.roll(p, 1, axis=0)
                weights = (
                    step / 4 * np.linalg.norm(np.cross(p - center, q - center), axis=1)
                )
                volume += float(weights.sum())
                moment += weights @ ((center + p + q) / 3)
        yield i, shape, bounds, volume, moment / volume, count


def check(case):
    index, shape, bounds, volume, center, count = case
    n = shape[10]
    program = [{"id": "part", "op": "add", "shape": shape}]
    with TemporaryDirectory() as tmp:
        result = measure(program, bounds, {}, [], Path(tmp))
    facts = result.get("facts") or {}
    if (
        result["status"] != "pass"
        or facts["faces"] != 2 + n * (count - 1)
        or facts["boundary_euler"] != 2
        or not math.isclose(facts["volume_mm3"], volume, rel_tol=1e-8)
        or math.dist(facts["center_mm"], center) > 1e-6
        or math.dist(bounds, facts["bounds"]) > 1e-6
    ):
        return {"index": index, "shape": shape, "result": result}
    # Negating BOTH axes preserves the second loop's winding, yet makes
    # all its rails meet at t=1/4. Endpoint and midpoint tests miss this.
    bad = shape.copy()
    start = 13 + 2 * n
    bad[start : start + 2 * n] = [-3 * x for x in shape[12 : 12 + 2 * n]]
    try:
        lower([{**program[0], "shape": bad}], {})
    except FeatureError as exc:
        if exc.code == "loft_nonconvex_or_collapsed_span":
            return None
    return {"index": index, "folded": bad}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=52813)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(check, cases(args.seed)))
    failures = [r for r in rows if r]
    print(
        json.dumps(
            {"seed": args.seed, "tested": 2 * len(rows), "unexpected": failures},
            allow_nan=False,
        )
    )
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
