"""Projected stock, complementary holders and entry controls on six stock sides."""

import argparse
import json
import math
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from tests.test_integrity import probe
from tests.test_reach import LONG, SPLIT
from tests.test_stages import TOOLS


def cases(seed):
    rng = random.Random(seed)
    for axis in range(3):
        for sign in (1, -1):
            for _ in range(3):
                low = [rng.randint(-32, 32) for _ in range(3)]
                depth = rng.randint(5, 12)
                origin = [v + 6 for v in low]
                origin[axis] = low[axis] + (48 - depth if sign > 0 else depth)
                if sign < 0:
                    origin[(axis + 2) % 3] += 32
                normal = [0, 0, 0]
                normal[axis] = sign
                u = [0, 0, 0]
                u[(axis + 1) % 3] = 1
                frame = ["profile3d", *origin, depth + 1, *normal, *u]
                side = "xyz"[axis] + ("max" if sign > 0 else "min")
                w, h = rng.randint(16, 30), rng.randint(12, 22)
                rect = [*frame, 4, 0, 0, w, 0, w, h, 0, h]
                radius = rng.uniform(0.4, 1.5)
                for kind in ("nested", "cap", "pair", "blocked"):
                    yield (
                        kind,
                        low,
                        side,
                        depth,
                        rect if kind in ("nested", "cap") else [*frame, *SPLIT[5:]],
                        radius,
                    )


def check(case):
    kind, low, side, depth, shape, r = case
    bounds = [*low, *(v + 48 for v in low)]
    stock = ["box", *low, 48, 48, 48]
    rough = {**LONG, "stickout_mm": 16}
    tools = [rough, TOOLS[1]]
    limit = 4.61 * depth
    target = 0.96
    if kind in ("nested", "cap"):
        tools[1] = {**rough, "cutter_radius_mm": r}
        target = 0.8
        expected = depth * (4 - math.pi) * r**2
        limit = expected * (1.01 if kind == "nested" else 0.99)
    query = {
        "tools": tools,
        "staged": True,
        "minimum_floor_fraction": target,
        "maximum_residual_mm3": limit,
        "single_entry": kind == "blocked",
    }
    report = probe([stock, shape], bounds, discover_access=query)["discovery"]
    if kind in ("blocked", "cap"):
        status = "unverified" if kind == "blocked" else "fail"
        if (
            report["status"] == status
            and "suggested" not in report
            and report.get("stages")
        ):
            return kind, None
    elif report["status"] == "pass":
        plan = report["plan"]
        if kind == "pair":
            good = len(plan) == 2 and all(
                t[side]["coverage"]["fraction"] < target
                for t in report["features"][0]["trials"]
            )
        else:
            good = (
                len(plan) == 1
                and plan[0]["tool_index"] == 1
                and math.isclose(
                    plan[0]["residual_mm3"], expected, rel_tol=1e-8, abs_tol=1e-7
                )
            )
        good &= math.isclose(
            sum(s["new_mm3"] for s in plan) + plan[-1]["residual_mm3"],
            report["projected_stock_mm3"],
            rel_tol=1e-8,
        )
        if (
            good
            and probe([stock, shape], bounds, billet_milling=report["suggested"])[
                "status"
            ]
            == "pass"
        ):
            return kind, None
    return "unexpected", {"case": case, "report": report}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=67373)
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
