"""Check rolling-disk areas, connected regions and reimported entry sweeps in six directions."""

import argparse
import json
import math
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from tests.test_integrity import probe

from .pocket_sweep import cases


def check(case):
    kind, bounds, cuts, area, _, side = case
    stock = ["box", *bounds[:3], 48, 48, 48]
    radius = 0.75
    if kind == "split":
        radius = 2
    tool = {
        "cutter_radius_mm": radius,
        "stickout_mm": 18,
        "holder_radius_mm": 4,
        "holder_clearance_mm": 0.1,
    }
    row = probe(
        [stock, *cuts],
        bounds,
        discover_access={"minimum_floor_fraction": 0.7, "tools": [tool]},
    )
    report = row["discovery"]
    if report["status"] != "pass" or report["total"] != 1:
        return "unexpected", {"case": case, "report": report}
    coverage = report["features"][0]["trials"][0][side]["coverage"]
    count = 2 if kind == "split" else 1
    corners = {"reflex": 5, "island": 4, "slot": 0, "split": 8}[kind]
    expected = corners * (1 - math.pi / 4) * radius**2
    if kind == "split":
        # Two square chambers joined by a 2 mm throat longer than the
        # diameter. Each chamber reaches one circular segment into it.
        angle = math.asin(1 / radius)
        segment = angle * radius**2 - math.sqrt(radius**2 - 1)
        expected += area - 128 - 2 * segment
    if (
        coverage["center_components"] == coverage["entries_checked"] == count
        and math.isclose(
            coverage["unreachable_mm2"], expected, rel_tol=1e-8, abs_tol=1e-8
        )
        and math.isclose(
            coverage["reachable_mm2"], area - expected, rel_tol=1e-8, abs_tol=1e-8
        )
        and len(report["suggested"]["access"]) == count
        and probe([stock, *cuts], bounds, billet_milling=report["suggested"])["status"]
        == "pass"
    ):
        return kind, None
    return "unexpected", {"case": case, "report": report}


def inputs(seed):
    rng = random.Random(seed)
    for case in cases(seed):
        if case[0] != "ledge":
            yield case
            continue
        _, bounds, cuts, _, _, side = case
        length = rng.uniform(5, 9)
        frame = cuts[0][:11]
        frame[4] += 3
        start = 8 + length
        profile = [
            *frame,
            12,
            0,
            0,
            8,
            0,
            8,
            3,
            start,
            3,
            start,
            0,
            start + 8,
            0,
            start + 8,
            8,
            start,
            8,
            start,
            5,
            8,
            5,
            8,
            8,
            0,
            8,
        ]
        # Translate local coordinates back to the middle of the stock.
        for j in range(12, len(profile), 2):
            profile[j] -= 12
            profile[j + 1] -= 4
        yield "split", bounds, [profile], 128 + 2 * length, 4, side


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=97531)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(check, inputs(args.seed)))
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
