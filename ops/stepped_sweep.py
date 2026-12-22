"""Six-sided stepped pockets, holder limits and analytical layer residuals."""

import argparse
import json
import math
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from tests.test_integrity import probe
from tests.test_stepped import LOWER, QUERY, UPPER


def cases(seed):
    rng = random.Random(seed)
    for i in range(3):
        for sign in (-1, 1):
            for _ in range(4):
                low = [rng.randint(-40, 40) for _ in range(3)]
                thickness = rng.uniform(2.6, 3.4)
                for kind in ("clear", "holder", "residual", "tooling"):
                    yield kind, i, sign, low, thickness


def check(case):
    kind, axis, sign, low, t = case
    a, b = (axis + 1) % 3, (axis + 2) % 3
    bounds = [*low, *(x + 48 for x in low)]

    def layer(depth, w, h):
        start = low.copy()
        start[a] += 24 - w / 2
        start[b] += 24 - h / 2
        start[axis] += 48 - depth if sign == 1 else -1
        size = [0] * 3
        size[a], size[b], size[axis] = w, h, depth + 1
        return ["box", *start, *size]

    shapes = [
        ["box", *low, 48, 48, 48],
        layer(6, 32, 22 if kind in ("holder", "tooling") else 24),
        layer(6 + t, 16, 12),
    ]
    expected = (4 - math.pi) * (24 + t)
    query = {
        **QUERY,
        "maximum_residual_mm3": expected + (-0.1 if kind == "residual" else 0.1),
    }
    if kind == "tooling":
        query["tools"] = [UPPER, LOWER, {**LOWER, "holder_radius_mm": 5.5}]
    row = probe(shapes, bounds, discover_access=query)["discovery"]
    if kind in ("holder", "residual"):
        good = row["status"] == "fail" and "suggested" not in row
        if kind == "holder":
            good = good and math.isclose(
                row["defect"]["clearance_mm"], -0.75, abs_tol=1e-8
            )
        else:
            good = good and math.isclose(
                row["defect"]["residual_mm3"], expected, rel_tol=1e-8
            )
    else:
        good = (
            row["status"] == "pass"
            and row["side"] == "xyz"[axis] + ("max" if sign > 0 else "min")
            and [p["tool_index"] for p in row["plan"]]
            == [0, 2 if kind == "tooling" else 1]
            and math.isclose(row["summary"]["residual_mm3"], expected, rel_tol=1e-8)
            and probe(shapes, bounds, billet_milling=row["suggested"])["status"]
            == "pass"
        )
    return (kind, None) if good else ("unexpected", {"case": case, "report": row})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=48371)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(check, cases(args.seed)))
    errors = [r for _, r in results if r]
    print(
        json.dumps(
            {
                "seed": args.seed,
                "counts": Counter(k for k, _ in results),
                "unexpected": errors,
            },
            allow_nan=False,
        )
    )
    raise SystemExit(int(bool(errors)))
