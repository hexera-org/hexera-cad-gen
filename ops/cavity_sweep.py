"""Sibling ordering, residual and clearance checks across all six stock sides."""

import argparse
import json
import math
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from tests.test_cavities import MOUTH, QUERY, SLOT
from tests.test_integrity import probe


def cases(seed):
    rng = random.Random(seed)
    for axis in range(3):
        for sign in (1, -1):
            for _ in range(2):
                low = [rng.randint(-40, 40) for _ in range(3)]
                t = rng.uniform(3.5, 4.5)
                for kind in ("order", "holder", "residual", "rough"):
                    yield kind, axis, sign, low, t


def check(case):
    kind, axis, sign, low, t = case
    a, b = (axis + 1) % 3, (axis + 2) % 3
    size = [0, 0, 0]
    size[axis], size[a], size[b] = 16, 64, 44
    bounds = [*low, *(lo + d for lo, d in zip(low, size, strict=True))]
    normal = [0, 0, 0]
    normal[axis] = sign
    hint = [0, 0, 0]
    hint[a] = 1

    def layer(shape, depth):
        start = low.copy()
        start[axis] += 16 - depth if sign > 0 else depth
        start[a] += shape[1]
        start[b] += shape[2] if sign > 0 else 44 - shape[2]
        return [shape[0] + "3d", *start, depth + 1, *normal, *hint, *shape[5:]]

    seat = [
        "profile",
        6 if kind == "holder" else 10,
        12,
        0,
        1,
        4,
        0,
        0,
        14,
        0,
        14,
        18,
        0,
        18,
    ]
    shapes = [
        ["box", *low, *size],
        layer(MOUTH, 6),
        layer(seat, 6 + t),
        layer(SLOT, 12),
    ]
    expected = (1 - math.pi / 4) * (120 + 4 * t)
    query = {
        **QUERY,
        "maximum_residual_mm3": expected + (-0.1 if kind == "residual" else 0.1),
    }
    rough = kind == "rough"
    if rough:
        query["roughing_radius_mm"] = 2
        query["residual_map"] = True
        query["maximum_remnant_mm3"] = 6
    report = probe(shapes, bounds, discover_access=query)["discovery"]
    if kind in ("order", "rough"):
        good = (
            report["status"] == "pass"
            and report["side"] == "xyz"[axis] + ("max" if sign > 0 else "min")
            and report["summary"]["tool_changes"] == 1
            and [s["level"] for s in report["plan"]]
            == ([0, 2, 1, 1] if rough else [0, 2, 1])
            and (
                not rough
                or math.isclose(
                    report["summary"]["fine_cut_mm3"],
                    12 * t * (1 - math.pi / 4),
                    rel_tol=1e-8,
                )
            )
            and math.isclose(report["summary"]["residual_mm3"], expected, rel_tol=1e-8)
            and math.isclose(
                report["projected_stock_mm3"],
                1624 * 6 + 252 * t + (100 + 25 * math.pi) * 6,
                rel_tol=1e-8,
            )
            and probe(shapes, bounds, billet_milling=report["suggested"])["status"]
            == "pass"
        )
        if good and rough:
            parts = report["plan"][-1]["remnants"]
            corrections = report["plan"][-1]["corrections"]
            z = low[axis] + (10 - t / 2 if sign > 0 else 6 + t / 2)
            corners = {
                (x, y) for x in (10, 23) for y in ((12, 29) if sign > 0 else (14, 31))
            }
            good = (
                report["summary"]["remnant_count"] == 9
                and len(corrections) == 4
                and all(
                    c["finish_indices"] == [c["rough_index"]]
                    and math.isclose(
                        c["new_mm3"], 3 * t * (1 - math.pi / 4), rel_tol=1e-8
                    )
                    for c in corrections
                )
                and len(parts) == 4
                and all(
                    math.isclose(p["centroid_mm"][axis], z, abs_tol=1e-7) for p in parts
                )
                and {
                    (
                        round(p["bounds_mm"][a] - low[a]),
                        round(p["bounds_mm"][b] - low[b]),
                    )
                    for p in parts
                }
                == corners
            )
    else:
        field, value = (
            ("clearance_mm", -2.25) if kind == "holder" else ("residual_mm3", expected)
        )
        good = (
            report["status"] == "fail"
            and "suggested" not in report
            and math.isclose(report["defect"].get(field, 0), value, rel_tol=1e-8)
        )
    return (kind, None) if good else ("unexpected", {"case": case, "report": report})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=41873)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(check, cases(args.seed)))
    errors = [r for _, r in rows if r]
    print(
        json.dumps(
            {
                "seed": args.seed,
                "counts": Counter(k for k, _ in rows),
                "unexpected": errors,
            },
            allow_nan=False,
        )
    )
    raise SystemExit(int(bool(errors)))
