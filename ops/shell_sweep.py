"""Rotated inward offsets and collapse controls; dimensions in millimeters."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad.language import FeatureError, lower
from data_gen.cad.session import measure
from data_gen.sweep import properties


def cases(seed):
    rng = np.random.default_rng(seed)
    for i in range(64):
        origin = rng.uniform(-40, 40, 3)
        u, v, z = np.linalg.qr(rng.normal(size=(3, 3)))[0]
        t = float(rng.uniform(0.8, 2.5))
        length = float(rng.uniform(26, 45))
        roles = [[], [0], [1], [0, 1]][(i // 4) % 4]
        start = 0 if 0 in roles else t
        end = length if 1 in roles else length - t
        r = float(rng.uniform(9, 14))
        if i % 4 == 0:
            n = int(rng.integers(3, 10))
            angle = math.tau * np.arange(n) / n
            xy = r * np.column_stack((np.cos(angle), np.sin(angle)))
            shape = [
                "profile3d",
                *origin.tolist(),
                length,
                *z.tolist(),
                *u.tolist(),
                n,
                *xy.ravel().tolist(),
            ]
            ring = origin + xy @ np.stack((u, v))
            points = np.vstack((ring, ring + z * length))
            bounds = np.r_[points.min(axis=0), points.max(axis=0)].tolist()
            inradius = r * math.cos(math.pi / n)
            volume = (
                n
                * math.tan(math.pi / n)
                * (length * inradius**2 - (end - start) * (inradius - t) ** 2)
            )
        elif i % 4 == 1:
            b = r + float(rng.uniform(-4, 4))
            shape = ["frustum", *origin.tolist(), *(length * z).tolist(), r, b]
            extent = np.sqrt(1 - z**2)
            tip = origin + z * length
            bounds = np.r_[
                np.minimum(origin - r * extent, tip - b * extent),
                np.maximum(origin + r * extent, tip + b * extent),
            ].tolist()

            def mass(h, a, b):
                return math.pi * h * (a * a + a * b + b * b) / 3

            angle = math.atan2(b - r, length)
            core = r - t / math.cos(angle)
            volume = mass(length, r, b) - mass(
                end - start,
                core + start * math.tan(angle),
                core + end * math.tan(angle),
            )
        elif i % 4 == 2:
            # Four independent slopes, yielding a nonconcentric rectangular loft.
            w, d = 2 * r, 2 * r + 5
            inset = rng.uniform(0, 4, 4)
            l, b, right, top = inset.tolist()
            xy = np.array(
                [
                    [0, 0],
                    [w, 0],
                    [w, d],
                    [0, d],
                    [l, b],
                    [w - right, b],
                    [w - right, d - top],
                    [l, d - top],
                ]
            )
            shape = [
                "loft",
                *origin.tolist(),
                *z.tolist(),
                *u.tolist(),
                4,
                0,
                *xy[:4].ravel().tolist(),
                length,
                *xy[4:].ravel().tolist(),
            ]
            points = origin + xy @ np.stack((u, v))
            points[4:] += length * z
            bounds = np.r_[points.min(axis=0), points.max(axis=0)].tolist()
            slopes = inset / length

            def integral(low, high, wall, slopes=slopes, w=w, d=d):
                result = 0
                for sign in (-1, 1):
                    h = (low + high) / 2 + sign * (high - low) / math.sqrt(12)
                    a, b, c, e = slopes * h + wall * np.sqrt(1 + slopes**2)
                    result += (w - a - c) * (d - b - e)
                return result * (high - low) / 2

            volume = integral(0, length, 0) - integral(start, end, t)
        else:
            corner = origin + u * length
            tip = corner + v * length
            bend = r + 5
            shape = [
                "sweep",
                *origin.tolist(),
                r,
                0,
                *corner.tolist(),
                bend,
                *tip.tolist(),
            ]
            bounds = properties(shape)["bounds"]
            path = 2 * length + (math.pi / 2 - 2) * bend
            volume = math.pi * (
                path * r**2 - (path - (2 - len(roles)) * t) * (r - t) ** 2
            )
        yield i, shape, t, roles, bounds, float(volume)


def check(case):
    index, shape, t, roles, bounds, volume = case
    steps = [
        {"id": "stock", "op": "add", "shape": shape},
        {"id": "skin", "op": "shell", "shape": ["walls", t, *roles]},
    ]
    with TemporaryDirectory() as tmp:
        row = measure(steps, bounds, {}, [], Path(tmp))
    if (
        row["status"] != "pass"
        or not math.isclose(row["facts"]["volume_mm3"], volume, rel_tol=1e-7)
        or row["facts"]["boundary_euler"] != 4 - 2 * len(roles)
        or any(
            abs(x - t) > 1e-6 for x in row["checks"]["shell_geometry"]["thicknesses_mm"]
        )
    ):
        return {"index": index, "steps": steps, "expected": volume, "result": row}
    steps[1]["shape"][1] = 50
    try:
        lower(steps, {})
    except FeatureError as exc:
        if exc.index == 1 and exc.code.startswith(("shell_", "invalid_shell")):
            return None
    return {"index": index, "collapsed": steps}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=62471)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(check, cases(args.seed)))
    failures = [r for r in rows if r]
    print(
        json.dumps(
            {"seed": args.seed, "tested": len(rows) * 2, "unexpected": failures},
            allow_nan=False,
        )
    )
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
