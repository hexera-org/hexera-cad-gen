"""Alternative uniform-pressure friction arm from concentric perforated flange faces."""

import math

import numpy as np

from . import clamp, plate_sheet


def effective_radius(plate, area):
    """Integral of radius over the contacting annulus minus all bolt bores."""
    inner, outer = plate["id"] / 2, plate["od"] / 2
    if not 0 < inner < outer or not math.isfinite(area) or area <= 0:
        raise ValueError("invalid annular seat")
    annulus = math.pi * (outer**2 - inner**2)
    first = math.tau * (outer**3 - inner**3) / 3
    circles = []
    for x, y, dia in [*plate["holes"], *plate.get("pockets", [])]:
        c, r = math.hypot(x, y), dia / 2
        if not (r > 0 and inner + r < c < outer - r) or any(
            math.dist([x, y], p) <= r + q for p, q in circles
        ):
            raise ValueError("not a disjoint perforated annulus")
        circles.append(([x, y], r))
        annulus -= math.pi * r**2
    if not math.isclose(annulus, area, rel_tol=1e-8, abs_tol=1e-5):
        raise ValueError("actual contact area differs from annulus")

    def integrate(order):
        # Polar quadrature about each bore center. Half a circle by symmetry.
        t, w = np.polynomial.legendre.leggauss(order)
        angle = math.pi * (1 + t) / 2
        removed = 0.0
        for center, r in circles:
            c = math.hypot(*center)
            radial = (r / 2 * (1 + t))[:, None]
            distance = np.hypot(c + radial * np.cos(angle), radial * np.sin(angle))
            removed += float(w @ (radial * distance) @ w) * math.pi * r / 2
        return (first - removed) / area

    a, b = integrate(12), integrate(24)
    if not inner < b < outer or abs(a - b) > 1e-7:
        raise ValueError("unconverged friction arm")
    return b


def compare(joint, record, policy):
    plate = plate_sheet.dimensions(joint)
    (seat,) = [
        r["seat"]
        for r in joint["assembly"]["pairs"]
        if set(r["parts"]) == {"plate", "hub"}
    ]
    if "mouth_chamfer_mm" in joint:
        size = joint["mouth_chamfer_mm"]
        if size != 0.20 or len(plate["pockets"]) != 2:
            raise ValueError("unexpected pocket relief")
        delta = joint.get("lug_size_delta_mm", 0)
        if not -0.005 <= delta <= 0.005:
            raise ValueError("invalid pocket size corner")
        plate["pockets"] = [
            [x, y, d + 2 * (size - delta)] for x, y, d in plate["pockets"]
        ]
    radius = effective_radius(plate, seat["area_mm2"])
    inputs = record["inputs"]
    if (
        not math.isclose(inputs["radius_mm"], plate["pcd"] / 2, abs_tol=1e-5)
        or len(plate["holes"]) != inputs["count"]
    ):
        raise ValueError("changed bolt circle")
    alt = clamp.window(**{**inputs, "radius_mm": radius}, policy=policy)
    return {
        "area_mm2": seat["area_mm2"],
        "effective_radius_mm": radius,
        "window": alt,
        "agrees": alt["status"] == record["window"]["status"],
        "manufacturing_qualified": False,
    }
