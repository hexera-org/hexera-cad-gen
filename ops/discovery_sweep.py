"""Blind and through feature recognition, holder and cutter limits on all six sides."""

import argparse
import json
import math
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from tests.test_integrity import probe


def cases(seed):
    rng = random.Random(seed)
    for axis in range(3):
        for high in (False, True):
            for kind in ("rectangle", "blind", "through"):
                for _ in range(6):
                    low = [rng.randint(-25, 25) for _ in range(3)]
                    high_corner = [v + 32 for v in low]
                    center = [v + rng.randint(12, 20) for v in low]
                    radius = rng.randint(2, 5)
                    depth = 32 if kind == "through" else rng.randint(6, 17)
                    center[axis] = low[axis] + (32 - depth if high else depth)
                    start = list(center)
                    if not high:
                        start[axis] = low[axis] - 1
                    if kind == "rectangle":
                        dims = [radius * 2] * 3
                        for j in range(3):
                            if j != axis:
                                start[j] -= radius
                        dims[axis] = depth + 1
                        shape = ["box", *start, *dims]
                    else:
                        shape = ["xyz"[axis], *start, depth + 1, radius]
                    yield (
                        kind,
                        [*low, *high_corner],
                        shape,
                        center,
                        radius,
                        depth,
                        "xyz"[axis] + ("max" if high else "min"),
                    )


def check(case):
    kind, bounds, shape, tip, radius, depth, side = case
    stock = ["box", *bounds[:3], 32, 32, 32]
    tool = {
        "cutter_radius_mm": radius - 0.5,
        "holder_radius_mm": 7,
        "holder_clearance_mm": 0.25,
        "stickout_mm": depth + 1,
    }
    tools = [
        {**tool, "stickout_mm": depth - 1.75},
        {**tool, "cutter_radius_mm": radius + 0.5},
        tool,
    ]
    row = probe([stock, shape], bounds, discover_access={"tools": tools})
    report = row["discovery"]
    if report["status"] == "pass" and report["total"] == 1:
        feature = report["features"][0]
        if (
            side in feature["tips"]
            and math.dist(tip, feature["tips"][side]) <= 1e-6
            and feature.get("through", False) == (kind == "through")
            and feature.get("rectangular", False) == (kind == "rectangle")
            and feature["tool_index"] == 2
            and abs(feature["radius_limit_mm"] - radius) < 1e-6
            and feature["trials"][0][side].get("holder_collision_mm3", 0) > 0
            and feature["trials"][1][side].get("cutter_collision_mm3", 0) > 0
            and feature["trials"][2][side]["status"] == "pass"
            and probe([stock, shape], bounds, billet_milling=report["suggested"])[
                "status"
            ]
            == "pass"
        ):
            return kind, None
    return "unexpected", {"case": case, "report": report}


def relief(case):
    """Rebuild from a proposed edit and rediscover both cylindrical segments."""
    kind, bounds, shape, _, radius, depth, _ = case
    stock = ["box", *bounds[:3], 32, 32, 32]
    tool = {
        "cutter_radius_mm": radius - 0.5,
        "holder_radius_mm": 7,
        "holder_clearance_mm": 0.25,
        "stickout_mm": depth - 1.75,
    }
    query = {"tools": [tool]}
    first = probe([stock, shape], bounds, discover_access=query)["discovery"]
    if "repair_trial" not in first:
        return "unexpected", {"case": case, "report": first}
    trial = first["repair_trial"]
    cut = trial["patches"][0][0]
    row = probe(
        [stock, shape, cut["shape"]],
        bounds,
        discover_access=query,
        billet_milling=trial["billet_milling"],
    )
    after = row["discovery"]
    if (
        row["status"] == after["status"] == "pass"
        and after["total"] == 2
        and sum(f["annular_shoulder"] for f in after["features"]) == 1
    ):
        return kind, None
    return "unexpected", {"case": case, "report": after}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=87119)
    parser.add_argument(
        "--relief",
        action="store_true",
        help="Check suggested holder cuts and rediscover stepped bores",
    )
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=4) as pool:
        inputs = cases(args.seed)
        if args.relief:
            rows = list(
                pool.map(relief, (case for case in inputs if case[0] != "rectangle"))
            )
        else:
            rows = list(pool.map(check, inputs))
    errors = [r for _, r in rows if r]
    print(
        json.dumps(
            {
                "seed": args.seed,
                "relief": args.relief,
                "counts": Counter(k for k, _ in rows),
                "unexpected": errors,
            },
            allow_nan=False,
        )
    )
    raise SystemExit(int(bool(errors)))
