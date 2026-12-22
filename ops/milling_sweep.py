"""Directional clearance controls with independent closed-form collision volumes."""

import argparse
import json
import math
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from tests.test_integrity import probe


def cases(seed, auto=False):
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
                        side if auto else None,
                    )


def check(case):
    mode, bounds, shapes, tool, expected, opening = case
    target = {**tool, "from": "auto"} if opening else tool
    # A transverse side may have a positive padded holder segment shorter
    # than the kernel floor, even though the axial side is well resolved.
    reach = tool["stickout_mm"] - tool["holder_clearance_mm"]
    if opening and any(
        0 < abs(limit - tool["tip_mm"][i % 3]) - reach < 0.001
        for i, limit in enumerate(bounds)
    ):
        try:
            probe(shapes, bounds, billet_milling={"access": [target]})
        except ValueError as exc:
            if str(exc) == "holder sweep too short to resolve":
                return "unresolvable_rejected", None
            raise
        return "unexpected", {"case": case, "accepted_unresolvable_segment": True}
    row = probe(shapes, bounds, billet_milling={"access": [target]})
    report = (row.get("checks") or {}).get("billet_milling", {})
    routes = report.get("targets", {}).get("test", {}).get("routes", {})
    route = routes.get(tool["from"][0], {})
    if opening:
        clear = [opening] if mode in ("clear", "reverse") else []
        if (
            len(routes) != 6
            or any(
                r["status"] != ("pass" if side in clear else "fail")
                for side, r in routes.items()
            )
            or report.get("directions", {}).get("clear_sides") != (clear or None)
        ):
            return "unexpected", {"case": case, "report": report}
    segment = "holder" if mode == "holder" else "cutter"
    measured = route.get("segments", {}).get(segment, {}).get("violation_mm3", -1)
    required = "fail" if expected else "pass"
    overall = "pass" if opening and mode == "reverse" else required
    if (
        row["status"] == report.get("status") == overall
        and route.get("status") == required
        and math.isclose(measured, expected, abs_tol=1e-6)
    ):
        return mode, None
    return "unexpected", {"case": case, "report": report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=59143)
    parser.add_argument(
        "--auto", action="store_true", help="Check all six approaches per witness"
    )
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(check, cases(args.seed, args.auto)))
    errors = [detail for _, detail in rows if detail]
    print(
        json.dumps(
            {
                "seed": args.seed,
                "auto": args.auto,
                "counts": Counter(status for status, _ in rows),
                "unexpected": errors,
            },
            allow_nan=False,
        )
    )
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
