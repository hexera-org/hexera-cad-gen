"""Offline fixed-axis probes with known sphere-to-sphere closest approaches."""

import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import fit, insertion

from . import mechanical_vision


def cases():
    # Orthogonal equal-length basis directions, independently chosen from
    # the rotation implementation. Axis = first cross second.
    for axis, u, v in (
        ([0, 0, 1], [1, 0, 0], [0, 1, 0]),
        ([0, 1, 0], [1, 0, 0], [0, 0, -1]),
        ([3, -4, 0], [0, 0, 1], [-0.8, -0.6, 0]),
        ([2, 2, 1], [2 / 3, -1 / 3, -2 / 3], [-1 / 3, 2 / 3, -2 / 3]),
    ):
        for degrees in (-90, 360):
            for gap in (-0.7, 0.1, 0.8):
                yield axis, u, v, degrees, gap


def check(case):
    axis, u, v, angle, gap = case
    pivot = [17, -21, 5]
    radius = 80
    # Worst point lies exactly between uniform samples 6 and 7.
    theta = math.radians(angle) * 13 / 32
    start = [p + radius * x for p, x in zip(pivot, u, strict=True)]
    target = [
        p + (radius + 2 + gap) * (math.cos(theta) * x + math.sin(theta) * y)
        for p, x, y in zip(pivot, u, v, strict=True)
    ]
    uniform = (
        math.hypot(
            2 + gap,
            2
            * math.sqrt(radius * (radius + 2 + gap))
            * math.sin(math.radians(angle) / 64),
        )
        - 2
    )
    if uniform <= 0.2:
        raise ValueError("fixture is not hidden between samples")
    with TemporaryDirectory() as tmp:

        def sphere(name, center):
            return mechanical_vision.make(
                [("add", ["sphere", *center, 1])], Path(tmp) / name
            ).read_bytes()

        a, b = sphere("moving", start), sphere("fixed", target)
        static = fit.check_bytes(a, b, 0.2)
        plan = insertion.rotation_contract(["moving"], ("moving", pivot, axis, angle))
        bounds = [x + sign for sign in (-1, 1) for x in start]
        report, samples = insertion.check(a, b, 0, plan, 0.2, static, bounds=bounds)
    expected = (
        "interference"
        if gap < 0
        else "insufficient_clearance"
        if gap < 0.2
        else "clear"
    )
    if (
        report["status"] != expected
        or static["status"] != "clear"
        or len(samples) < 2
        or samples[0]["measurement"]["distance_mm"] <= 0.2
        or (expected == "clear" and report["lower_bound_mm"] > gap + 1e-6)
    ):
        raise ValueError(f"unexpected angular result: {axis}, {angle}, {gap}, {report}")
    return report["status"]


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(check, cases()))
    print(json.dumps({k: results.count(k) for k in sorted(set(results))}))
