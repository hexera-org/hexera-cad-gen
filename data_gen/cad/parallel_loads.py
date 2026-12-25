"""Closed-form stop checks for upright parallelograms with a forward output arm."""

import math


def peaks(row, policy):
    """Independent of the sampled closure solver. Not valid for general four-bars."""
    metrics = row["metrics"]
    a, b, c, d = (complex(*xy) for xy in metrics["axes_mm"])
    ground = d - a
    h = abs(b - a)
    out = complex(*row["output_mm"]) - d
    lo, hi = metrics["limits_rad"]
    if not (
        abs(ground) > 1e-5
        and h > 1e-5
        and abs(out) > 1e-5
        and -math.pi / 2 < lo < 0 < hi < math.pi / 2
        and abs((b - a) - (c - d)) < 1e-6
        and abs((b - a) / h - 1j * ground / abs(ground)) < 1e-7
        and abs(out / abs(out) - ground / abs(ground)) < 1e-7
    ):
        raise ValueError("not an upright parallelogram")
    k = abs(out) / h
    result = {}
    for angle in (lo, hi):
        # For a positive 1 N tangent load, the rod is in compression.
        # Both web force components are affine in tan(theta), or proportional
        # to sec(theta). The D reaction squared is convex in tan(theta).
        axial = k * math.tan(angle)
        rod = k / math.cos(angle)
        forces = {
            "lever": (axial, k),
            "horn": (-axial, -k),
            "rod": (-rod, 0),
            "output": (0, 1),
        }
        for name, (n, q) in forces.items():
            mode = name + "_normal"
            for cut in row["sections"][name]:
                width = cut["fibres_mm"][1] - cut["fibres_mm"][0]
                moment = q * cut["remaining_mm"] + n * cut["offset_mm"]
                sigma = (abs(n) + 6 * abs(moment) / width) / cut["area_mm2"]
                result[mode] = max(result.get(mode, 0), sigma / policy.plate_limit_mpa)
        reaction = math.hypot(rod - math.sin(angle), math.cos(angle))
        for pin, load in zip(row["pins"], (rod, rod, rod, reaction), strict=True):
            diameter = pin["diameter_mm"]
            area = math.pi * (diameter / 2) ** 2
            bearing = diameter * min(pin["lands_mm"].values())
            result["single_shear"] = max(
                result.get("single_shear", 0),
                load / (area * policy.pin_shear_limit_mpa),
            )
            result["bearing"] = max(
                result.get("bearing", 0), load / (bearing * policy.bearing_limit_mpa)
            )
        weak = min(min(cut["iz_mm4"], cut["it_mm4"]) for cut in row["sections"]["rod"])
        buckling = rod * (abs(ground) / math.pi) ** 2 / (policy.modulus_mpa * weak)
        result["rod_buckling"] = max(result.get("rod_buckling", 0), buckling)
    return result


def verify(row, policy):
    expected = peaks(row, policy)
    if (
        set(row["critical"]) != set(expected)
        or not all(
            math.isclose(
                value, row["critical"][name]["per_n"], rel_tol=1e-7, abs_tol=1e-10
            )
            for name, value in expected.items()
        )
        or not math.isclose(
            row["screen_limit_n"],
            1 / (policy.factor * max(expected.values())),
            rel_tol=1e-7,
        )
    ):
        raise ValueError("load envelope mismatch")
