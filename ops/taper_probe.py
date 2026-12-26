"""Analytic shaft/cone cross-check independent of global solid Boolean operations."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import critic, thread
from data_gen.strict import key

from .production_metadata import HOLD, write
from .strength_study import read
from .vehicle_checks import require

LEVELS = (128, 512, 1536)
ANGLES = (-0.25, -0.05, 0.05, 0.25)


def profile(measured, request):
    pin, shaft = measured["pin"], measured["shaft"]
    require(
        set(pin) == {"Cone", "Plane"} and set(shaft) == {"Cone", "Plane", "Cylinder"},
        "unsupported taper surfaces",
    )
    (outer,) = shaft["Cylinder"]
    (seat,) = shaft["Cone"]
    (tool,) = pin["Cone"]
    length = request["half_length_mm"]
    slope = request["slope"]
    height = request["z_mm"]
    radius = request["small_radius_mm"] + length * slope
    shaft_radius = outer[6]
    require(
        math.dist(outer[:2], [0, 0]) < 1e-8
        and math.dist(outer[3:6], [0, 0, 1]) < 1e-8
        and 0 < shaft_radius < length
        and 0 < slope < 0.1
        and radius > length * slope,
        "unsupported shaft",
    )
    cone = [-length, 0, height, -1, 0, 0, radius + length * slope, math.atan(slope)]
    require(
        all(math.dist(p, cone) < 1e-8 for p in (tool, seat)), "changed cone profile"
    )
    for body, axis, limits in [
        (pin, [1, 0, 0], [-length, length]),
        (shaft, [0, 0, 1], [-20, 24]),
    ]:
        require(
            all(math.dist(p[:3], axis) < 1e-8 for p in body["Plane"])
            and math.dist(sorted(-p[3] for p in body["Plane"]), limits) < 1e-8,
            "changed end planes",
        )
    require(
        radius + length * slope < min(height + 20, 24 - height), "shaft ends clip cone"
    )
    return shaft_radius, radius, slope


def volume(shaft, radius, slope, angle, n):
    """Midpoint integration of exact Y intervals on an XZ grid.

    At fixed X,Z the rotated cone gives a quadratic inequality in Y.
    Intersect its interval with the shaft cylinder; subtract the stationary
    bore. Use symmetry in Z and cluster samples toward the cone tangency.
    """
    require(
        n in LEVELS
        and abs(angle) <= 0.25
        and 0 <= slope < 0.1
        and 0 < shaft <= 10
        and radius > shaft * slope,
        "unsupported quadrature",
    )
    a = math.radians(angle)
    c, s = math.cos(a), math.sin(a)
    A = c * c - (slope * s) ** 2
    u = (np.arange(n) + 0.5) * math.pi / (2 * n)
    total = 0.0
    for x in np.array_split((np.arange(n) + 0.5) * 2 * shaft / n - shaft, n // 64):
        x = x[:, None]
        wall = np.sqrt(shaft**2 - x * x)
        r = radius - slope * x * c
        mid = (x * s * c - r * slope * s) / A
        peak = np.sqrt(r * r - (x * s) ** 2 + A * mid**2)
        z = peak * np.sin(u)
        half = peak * np.cos(u) / math.sqrt(A)
        lo = np.maximum(-wall, mid - half)
        hi = np.minimum(wall, mid + half)
        bore = np.sqrt(np.maximum(0, (radius - slope * x) ** 2 - z * z))
        span = np.maximum(0, hi - lo)
        shared = np.maximum(0, np.minimum(hi, bore) - np.maximum(lo, -bore))
        total += float(np.sum((span - shared) * peak * np.cos(u)))
    return total * 2 * (2 * shaft / n) * (math.pi / (2 * n))


def angular_volume(shaft, radius, slope, angle, n):
    """Independent cylindrical integration: exact angular change at fixed rho,Z.

    For a given Z and distance rho from the shaft axis, the seated pin and
    bore occupy identical arcs, displaced by the twist. Integrate the arc
    length of material that enters the shaft, rather than a Y chord.
    """
    require(
        n in LEVELS
        and abs(angle) <= 0.25
        and 0 < shaft <= 10
        and 0 <= slope < 0.1
        and radius > shaft * slope,
        "unsupported angular integration",
    )
    # The cone inequality becomes a quadratic in x = rho*cos(phi):
    # (1+slope²)x² - 2*radius*slope*x + radius²-rho²-z² >= 0.
    a = 1 + slope**2
    step = abs(math.radians(angle))
    total = 0.0
    u = (np.arange(n) + 0.5) * math.pi / (2 * n)
    for rho in np.array_split((np.arange(n) + 0.5) * shaft / n, n // 64):
        rho = rho[:, None]
        # Below this level every angle is already inside the bore. Above
        # the upper limit none are inside. Cluster at both ends of the band.
        x0 = np.minimum(radius * slope / a, rho)
        low = np.sqrt(np.maximum(0, (radius - slope * x0) ** 2 - rho**2 + x0**2))
        high = radius + slope * rho
        z = low + (high - low) * np.sin(u) ** 2
        disc = np.sqrt(np.maximum(0, a * (rho**2 + z**2) - radius**2))
        left = np.arccos(np.clip((radius * slope + disc) / (a * rho), -1, 1))
        right = np.arccos(np.clip((radius * slope - disc) / (a * rho), -1, 1))
        # Two symmetric gaps [left,right] and [-right,-left]. Subtract
        # same-gap and cross-gap intersections including the periodic seam.
        length = right - left
        moved = 2 * np.minimum(length, step)
        for center in (left + right, 2 * math.pi - left - right):
            moved -= np.maximum(0, length - np.abs(center - step))
        total += float(
            np.sum(rho * np.maximum(0, moved) * (high - low) * np.sin(2 * u))
        )
    return total * 2 * (shaft / n) * (math.pi / (2 * n))


def margins(point, pose, params, z0):
    shaft, radius, slope = params
    x, y, z = point["world_mm"]
    u, v, w = pose["pin_local_mm"]
    scale = math.hypot(1, slope)
    # Signed lower distances to the three ideal bounding surfaces. End planes
    # are outside the shaft/cone interaction region by construction.
    return [
        shaft - math.hypot(x, y),
        (math.hypot(y, z - z0) - radius + slope * x) / scale,
        (radius - slope * u - math.hypot(v, w - z0)) / scale,
    ]


def evaluate(meta, req, measured):
    design = meta["request"]
    params = profile(measured, design)
    samples = meta["reinspection"]["interfaces"]["shaft"]["twist"]
    require(tuple(x["angle_deg"] for x in samples) == ANGLES, "changed angle grid")
    results = []
    for sample, point, pose in zip(
        samples, req["points"], measured["poses"], strict=True
    ):
        angle = sample["angle_deg"]
        require(
            point["angle_deg"] == angle
            and math.dist(pose["pin_local_mm"], sample["witness"]["pin_local_mm"])
            < 1e-8,
            "incorrect witness rotation",
        )
        gaps = margins(point, pose, params, design["z_mm"])
        bound = min(
            *gaps, *(pose[name]["boundary_distance_mm"] for name in ("pin", "shaft"))
        )
        inside = all(pose[k]["inside"] for k in ("pin", "shaft")) and bound > 1e-6
        estimates = [volume(*params, angle, n) for n in LEVELS]
        angular = [angular_volume(*params, angle, n) for n in LEVELS]
        last = estimates[-1]
        change = abs(last - estimates[-2])
        consistent = (
            last > 0
            and max(change, abs(angular[-1] - angular[-2]), abs(angular[-1] - last))
            < 0.005 * last
        )
        original = sample["overlap_mm3"]
        require(
            math.isfinite(original)
            and original >= 0
            and all(math.isfinite(x) and x >= 0 for x in estimates + angular),
            "invalid overlap",
        )
        results.append(
            {
                "angle_deg": angle,
                "world_mm": point["world_mm"],
                "analytic_margins_mm": gaps,
                "common_interior": inside,
                "conservative_ball_radius_mm": bound / 2 if inside else None,
                "boolean_mm3": original,
                "integral_mm3": estimates,
                "angular_integral_mm3": angular,
                "last_change_mm3": change,
                "refinement_stable": consistent,
                "boolean_flag": not inside
                or not consistent
                or abs(original - last) > 0.01 * last,
            }
        )
    for lo, hi in zip(results[:2], reversed(results[2:]), strict=True):
        require(
            math.isclose(lo["integral_mm3"][-1], hi["integral_mm3"][-1], abs_tol=1e-9),
            "broken mirror symmetry",
        )
    return {
        "schema": "hexera/taper-probe/1",
        **HOLD,
        "scope": "Shaft only. Independent ideal-cone quadrature; refinement and 1% Boolean discrepancy screens, not error bounds or load ratings. No clearance credit.",
        "step_sha256": req["sha256"],
        "taper_id": key(meta),
        "surface_check": measured,
        "levels": list(LEVELS),
        "poses": results,
    }


def run(folder, *, verify=False):
    dest = folder / "Concept"
    meta = read(dest, "taper.step.json")
    req = {
        "signatures": meta["build"]["signatures"],
        "sha256": meta["sha256"],
        "points": [
            {"angle_deg": x["angle_deg"], "world_mm": x["witness"]["world_mm"]}
            for x in meta["reinspection"]["interfaces"]["shaft"]["twist"]
        ],
    }
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "taper.step").write_bytes(critic._artifact(dest, "taper.step"))
        measured = thread._worker(work, "cad.taper_probe_worker", req, "probe.json")
    result = evaluate(meta, req, measured)
    if verify:
        require(key(result) == key(read(dest, "probe.json")), "changed taper probe")
    else:
        write(dest / "probe.json", result)
    return result
