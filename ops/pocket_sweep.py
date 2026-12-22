"""Independent planar disk and projection controls in six stock directions."""

import argparse
import json
import math
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from tests.test_integrity import probe


def cases(seed):
    rng = random.Random(seed)
    for i in range(3):
        for sign in (-1, 1):
            for _ in range(5):
                r = rng.uniform(2, 4)
                d = rng.randint(6, 12)
                center = [rng.randint(-20, 20) for _ in range(3)]
                low = [v - 24 for v in center]
                high = [v + 24 for v in center]
                center[i] += sign * (24 - d)
                axis = [0, 0, 0]
                axis[i] = sign
                u = [0, 0, 0]
                u[(i + 1) % 3] = 1
                frame = [*center, d + 1, *axis, *u]
                for kind, coords, area, radius in (
                    (
                        "reflex",
                        [6, 0, 0, 18, 0, 18, r, r, r, r, 16, 0, 16],
                        r * (34 - r),
                        r * (2 - math.sqrt(2)),
                    ),
                    (
                        "island",
                        [
                            4,
                            -16,
                            -10,
                            16,
                            -10,
                            16,
                            10,
                            -16,
                            10,
                            4,
                            -16 + 2 * r,
                            -8,
                            -16 + 2 * r,
                            8,
                            16 - 2 * r,
                            8,
                            16 - 2 * r,
                            -8,
                        ],
                        640 - 16 * (32 - 4 * r),
                        r,
                    ),
                    (
                        "slot",
                        [4, -8, -r, 0, 8, -r, 1, 8, r, 0, -8, r, 1],
                        32 * r + math.pi * r * r,
                        r,
                    ),
                    ("ledge", [4, -10, -8, 10, -8, 10, 8, -10, 8], 320, 8),
                ):
                    shape = [
                        "arcprofile3d" if kind == "slot" else "profile3d",
                        *frame,
                        *coords,
                    ]
                    cuts = [shape]
                    if kind == "ledge":
                        shape[4] = d - 2
                        mouth = center.copy()
                        mouth[i] += sign * (d - 3)
                        cuts.append(
                            [
                                "profile3d",
                                *mouth,
                                4,
                                *axis,
                                *u,
                                4,
                                -6,
                                -5,
                                6,
                                -5,
                                6,
                                5,
                                -6,
                                5,
                            ]
                        )
                    yield (
                        kind,
                        [*low, *high],
                        cuts,
                        area,
                        radius,
                        "xyz"[i] + ("max" if sign > 0 else "min"),
                    )


def check(case):
    kind, bounds, cuts, area, radius, side = case
    shapes = [["box", *bounds[:3], 48, 48, 48], *cuts]
    tool = {
        "cutter_radius_mm": 1,
        "holder_radius_mm": 3,
        "stickout_mm": 16,
        "holder_clearance_mm": 0.25,
    }
    result = probe(shapes, bounds, discover_access={"tools": [tool]})
    report = result["discovery"]
    floors = [
        f
        for f in report.get("features", [])
        if side in f["tips"]
        and math.isclose(f.get("floor_area_mm2", 0), area, rel_tol=1e-8)
    ]
    if len(floors) == 1:
        floor = floors[0]
        if (
            floor["radius_limit_mm"] <= radius + 1e-6
            and floor["radius_upper_mm"] >= radius - 1e-6
            and floor["radius_upper_mm"] - floor["radius_limit_mm"] < 0.01
            and floor["trials"][0][side]["status"] == "pass"
        ):
            if kind == "ledge":
                if (
                    report.get("occluded")
                    and report["status"] == "fail"
                    and math.isclose(floor["obstruction_mm3"], 400, abs_tol=1e-6)
                    and "suggested" not in report
                ):
                    return kind, None
            elif (
                report["status"] == "pass"
                and floor["obstruction_mm3"] == 0
                and probe(shapes, bounds, billet_milling=report["suggested"])["status"]
                == "pass"
            ):
                return kind, None
    return "unexpected", {"case": case, "status": result["status"], "report": report}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=95231)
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
