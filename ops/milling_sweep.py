"""Directional clearance controls with independent closed-form collision volumes."""

import argparse
import json
import math
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from tests.test_integrity import probe


def cases(seed):
    rng = random.Random(seed)
    for i, axis in enumerate("xyz"):
        for high in (True, False):
            side = axis + ("max" if high else "min")
            for mode in ("clear", "holder", "cutter", "reverse"):
                for _ in range(5):
                    lo = [rng.uniform(-50, 50) for _ in range(3)]
                    hi = [v + 24 for v in lo]
                    tip = [v + rng.uniform(10, 14) for v in lo]
                    depth = rng.uniform(5, 14)
                    tip[i] = hi[i] - depth if high else lo[i] + depth
                    start = list(tip)
                    if not high:
                        start[i] = lo[i] - 1
                    radius = rng.uniform(1, 3)
                    cutter = radius + (0.4 if mode == "cutter" else -0.25)
                    reach = depth - 2 if mode == "holder" else 25
                    tool = {
                        "id": "test",
                        "tip_mm": tip,
                        "from": [side],
                        "cutter_radius_mm": cutter,
                        "stickout_mm": reach + 0.25,
                        "holder_radius_mm": 5,
                        "holder_clearance_mm": 0.25,
                    }
                    if mode == "reverse":
                        tool["from"] = [axis + ("min" if high else "max")]
                    expected = {
                        "clear": 0,
                        "holder": 2 * math.pi * (5.25**2 - radius**2),
                        "cutter": math.pi * depth * (cutter**2 - radius**2),
                        "reverse": math.pi * (24 - depth) * cutter**2,
                    }[mode]
                    yield (
                        mode,
                        [*lo, *hi],
                        [["box", *lo, 24, 24, 24], [axis, *start, depth + 1, radius]],
                        tool,
                        expected,
                    )


def check(case):
    mode, bounds, shapes, tool, expected = case
    row = probe(shapes, bounds, billet_milling={"access": [tool]})
    report = (row.get("checks") or {}).get("billet_milling", {})
    route = (
        report.get("targets", {})
        .get("test", {})
        .get("routes", {})
        .get(tool["from"][0], {})
    )
    segment = "holder" if mode == "holder" else "cutter"
    measured = route.get("segments", {}).get(segment, {}).get("violation_mm3", -1)
    if row["status"] == report.get("status") == route.get("status") == (
        "fail" if expected else "pass"
    ) and math.isclose(measured, expected, abs_tol=1e-6):
        return mode, None
    return "unexpected", {"case": case, "report": report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=59143)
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
