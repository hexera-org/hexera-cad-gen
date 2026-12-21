"""Rotated, mixed finish chains. Closed-form section area, perimeter and supports."""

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
    index, stock, _, center, width, height, length = case
    shape = stock["shape"]
    axis = np.array(shape[5:8])
    hint = np.array(shape[8:11])
    u = hint - axis * (hint @ axis)
    u /= np.linalg.norm(u)
    v = np.cross(axis, u)
    # Through window in an independently solved outer profile.
    origin = center - axis * (length / 2 + 1)
    w, h = width / 4, height / 4
    opening = {
        "id": "opening",
        "op": "cut",
        "shape": [
            "profile3d",
            *origin.tolist(),
            length + 2,
            *axis.tolist(),
            *u.tolist(),
            4,
            -w,
            -h,
            w,
            -h,
            w,
            h,
            -w,
            h,
        ],
    }
    radius = min(w, h) / 3
    bevel = radius * 0.75
    inner = radius * 0.6

    def finish(op, size, count, near=None):
        selector = ["edges", size, *axis.tolist(), count]
        if near is not None:
            selector.extend([*near.tolist(), radius / 10])
        return {"id": op, "op": op, "shape": selector}

    corner = center - width / 2 * u - height / 2 * v
    chain = [finish("fillet", radius, 1, corner), finish("chamfer", bevel, 3)]
    chain.insert(index % 3, finish("inner_fillet", inner, 4))
    # Compute the six axis supports directly from the local section. Only the
    # (-u,-v) corner has a quarter circle; all others have flat bevels.
    bounds = []
    for sign in (-1, 1):
        for i in range(3):
            a, b = sign * u[i], sign * v[i]
            offset = (
                width / 2 * abs(a) + height / 2 * abs(b) + length / 2 * abs(axis[i])
            )
            shrink = (
                radius * (abs(a) + abs(b) - math.hypot(a, b))
                if a < 0 and b < 0
                else bevel * min(abs(a), abs(b))
            )
            bounds.append(float(center[i] + sign * (offset - shrink)))
    with TemporaryDirectory() as tmp:
        result = measure(
            [stock, opening, *chain], bounds, {"w": width, "h": height}, [], Path(tmp)
        )
    area = (
        width * height
        - 4 * w * h
        + (4 * inner**2 - radius**2) * (1 - math.pi / 4)
        - 1.5 * bevel**2
    )
    perimeter = (
        2 * (width + height)
        + 4 * (w + h)
        - (4 * inner + radius) * (2 - math.pi / 2)
        - 3 * bevel * (2 - math.sqrt(2))
    )
    facts = result.get("facts") or {}
    if (
        result["status"] != "pass"
        or facts["faces"] != 18
        or facts["boundary_euler"] != 0
        or math.dist(facts["bounds"], bounds) > 1e-6
        or not math.isclose(facts["volume_mm3"], area * length, rel_tol=1e-7)
        or not math.isclose(
            facts["area_mm2"], 2 * area + length * perimeter, rel_tol=1e-7
        )
        or result["checks"]["edge_finish"]["matched_faces"] != 8
    ):
        return {
            "index": index,
            "facts": facts,
            "checks": result["checks"],
            "error": result.get("finish_error"),
            "expected_bounds": bounds,
        }
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=49139)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(check, cases(args.seed)))
    errors = [r for r in rows if r]
    print(
        json.dumps(
            {"seed": args.seed, "tested": len(rows), "unexpected": errors},
            allow_nan=False,
        )
    )
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
