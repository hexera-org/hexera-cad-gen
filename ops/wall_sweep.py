"""Repeatable, offline STEP stress test with independently known web widths."""

import argparse
import json
import math
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from tests.test_integrity import BOUNDS, PLATE, probe


def cases(seed):
    rng = random.Random(seed)
    for n in range(20):
        angle = rng.uniform(-175, 175)
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        r = rng.uniform(1, 2.5)
        t = rng.uniform(0.01, 0.47) if n % 2 else rng.uniform(0.52, 1.25)
        w = rng.uniform(4, 20)
        dx = (w * abs(c) + t * abs(s)) / 2
        dy = (w * abs(s) + t * abs(c)) / 2
        yield (
            "rotated",
            t,
            [["rotbox", 23, -8, 0, w, t, 6, angle]],
            [23 - dx, -8 - dy, 0, 23 + dx, -8 + dy, 6],
        )
        yield (
            "eccentric",
            t,
            [
                ["z", 0, 0, 0, 6, 10],
                ["z", (10 - t - r) * c, (10 - t - r) * s, -1, 8, r],
            ],
            [-10, -10, 0, 10, 10, 6],
        )
        yield (
            "web",
            t,
            [
                PLATE,
                ["z", 15, 10, -1, 8, r],
                ["z", 15 + (2 * r + t) * c, 10 + (2 * r + t) * s, -1, 8, r],
            ],
            BOUNDS,
        )
        yield "side_x", t, [PLATE, ["x", -1, 10, t + 1, 32, 1]], BOUNDS
        yield "side_y", t, [PLATE, ["y", 15, -1, 6 - t - 1, 22, 1]], BOUNDS
        yield "annular_floor", t, [PLATE, ["ring_z", 15, 10, t, 8, 3, 6]], BOUNDS


def check(case):
    name, thickness, shapes, bounds = case
    row = probe(shapes, bounds)
    checks = row.get("checks") or {}
    wall = checks.get("wall_screen", checks.get("thin_planar_web", {}))
    expected = "pass" if thickness >= 0.5 else "fail"
    if row["status"] == wall.get("status") == expected and (
        expected == "pass"
        or math.isclose(wall.get("measured_mm", -1), thickness, abs_tol=1e-6)
    ):
        return expected, None
    return "unexpected", {
        "family": name,
        "expected_mm": thickness,
        "shapes": shapes,
        "bounds": bounds,
        "status": row["status"],
        "wall": wall,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=55219)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(check, cases(args.seed)))
    errors = [detail for _, detail in rows if detail]
    print(
        json.dumps(
            {
                "seed": args.seed,
                "counts": Counter(status for status, _ in rows),
                "unexpected": errors,
            },
            allow_nan=False,
        )
    )
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
