"""Circular finish policy, straight-contact credit and independent section integrals."""

import math
from dataclasses import asdict
from functools import lru_cache
from itertools import product

from . import face_drive, face_tolerance

ROOT = 0.15
FLOOR = 0.20
TIP = 0.10
MOUTH = 0.20
ERROR = 0.02
MOUTH_LOSS = MOUTH + ERROR
LAND_LOSS = MOUTH_LOSS + TIP + ERROR


def check(profile, *args, offset=0.025, radial_error=0.005):
    # The root lies inside a 45 degree relief triangle. Keep the bottom
    # radius completely beyond the longest possible projection.
    if ROOT + ERROR >= MOUTH - ERROR or FLOOR + ERROR >= 0.4 - 2 * 0.05:
        raise ValueError("finish interference")
    return face_tolerance.check(
        profile,
        *args,
        offset=offset,
        land_loss=LAND_LOSS,
        mouth_loss=MOUTH_LOSS,
        radial_error=radial_error,
    )


@lru_cache(maxsize=64)
def search(pcd, od, inner, holes, plate, thick, clearance, torque, factor, um=25):
    if type(um) is not int or not 25 <= um <= 30 or od != pcd + 16:
        raise ValueError("unsupported machining envelope")
    best = None
    winner = None
    total = passed = 0
    for size, step, microns in product(range(30, 49), range(-30, 21), range(40, 51)):
        total += 1
        r = pcd / 2 - step / 10
        if (
            microns <= um + 10
            or min(od / 2 - r, r - inner)
            < size / 10 + microns / 1000 + 0.06 + MOUTH_LOSS + 2.5
            or 4 * math.degrees(math.asin((microns + um + 10) / (2000 * r))) > 0.5
        ):
            continue
        p = face_drive.Profile(size / 10, 3.4, microns / 1000, step / 10)
        trial = check(
            p,
            pcd,
            od,
            inner,
            holes,
            plate,
            thick,
            clearance,
            torque,
            factor,
            offset=um / 1000,
        )
        if trial["failures"]:
            continue
        passed += 1
        loads = trial["loads"]
        score = max(
            *(loads[k] / v for k, v in face_tolerance.LIMITS.items()),
            2.5 / loads["web_mm"],
            *(v["reversal_bound_deg"] / 0.5 for v in trial["elastic"]),
            *(1 - v["remaining_clearance_mm"] / clearance for v in trial["elastic"]),
        )
        if best is None or score < best:
            winner, best = p, score
    return winner, total, passed, best


def select(pattern, stack, diameter, inner, clearance, torque, factor):
    p, total, passed, best = search(
        2 * pattern.pitch_radius,
        diameter,
        inner,
        pattern.count,
        stack.plate,
        pattern.top,
        clearance,
        torque,
        factor,
    )
    if p is None:
        raise ValueError("no finished profile at 25 um")
    return p, {
        "selected": asdict(p),
        "grid_size": total,
        "feasible": passed,
        "utilization": best,
        "release": "HOLD",
        "manufacturing_qualified": False,
    }


def delta(radius, pocket):
    """Signed volume per station by revolving a square minus a quadrant and a triangle."""
    f, c, sign = (FLOOR, MOUTH, -1) if pocket else (ROOT, TIP, 1)
    area = f**2 * (1 - math.pi / 4)
    moment = f**3 * (5 / 6 - math.pi / 4)
    fillet = math.tau * (radius * area + sign * moment)
    chamfer = math.pi * c * c * (radius - sign * c / 3)
    return fillet - chamfer


def overlap(stroke, profile, *, size_delta=0):
    """Integrate the interfering lens including the two 45-degree runouts."""
    r = profile.radius + size_delta
    b = profile.radius + profile.gap - size_delta
    if not 0 <= stroke <= 0.121:
        raise ValueError("unsupported finish probe")
    if stroke <= profile.gap - 2 * size_delta:
        return 0.0

    def section(a, b):
        if stroke <= b - a:
            return 0.0
        x = (a * a - b * b + stroke**2) / (2 * stroke)
        return (
            a * a * math.acos(-x / a)
            - b * b * math.acos((stroke - x) / b)
            + stroke * math.sqrt(a * a - x * x)
        )

    # At the largest test stroke the root may enter the overlap zone.
    # Midpoints in depth; use the circular root profile, not a conical proxy.
    n = 2048
    straight = (profile.height - MOUTH - TIP) * section(r, b)
    # Continue through the entire root. Its radius grows towards the
    # seating plane, so the straight-wall tangency is not the last hit.
    end = MOUTH
    areas = []
    for i in range(n):
        z = (i + 0.5) * end / n
        a = r
        if MOUTH - z < ROOT:
            a += ROOT - math.sqrt(ROOT**2 - (ROOT - MOUTH + z) ** 2)
        areas.append(section(a, b + z) + section(r - z, b))
    return straight + math.fsum(areas) * end / n


def verify_section(group, xy, profile, *, pocket, size_delta=0):
    """Require continuous, full circular trims and both adjacent planes."""
    r = profile.radius + (profile.gap - size_delta if pocket else size_delta)
    h = profile.height + (0.4 if pocket else 0)
    f, c, sign = (FLOOR, MOUTH, -1) if pocket else (ROOT, TIP, 1)
    major = r + sign * f
    low, high = (-h + f, -c) if pocket else (-h + c, -f)
    order = ["Torus", "Cylinder", "Cone"] if pocket else ["Cone", "Cylinder", "Torus"]
    radii = [r - (f if pocket else c), r, r, r + (c if pocket else f)]
    depths = [-h, low, high, 0]
    areas = {
        "Torus": math.tau * f * (math.pi * major / 2 - sign * f),
        "Cone": math.pi * (2 * r - sign * c) * c * math.sqrt(2),
        "Cylinder": math.tau * r * (high - low),
    }
    for i, kind in enumerate(order):
        row = group[kind]
        support = row["support"]
        expected = {"Cylinder": [r], "Torus": [major, f], "Cone": [r, math.pi / 4]}[
            kind
        ]
        if not (
            row["type"] == kind
            and math.dist(support[:2], xy) < 1e-6
            and math.dist(support[6:], expected) < 1e-6
            and math.hypot(*support[3:5]) < 1e-6
            and abs(abs(support[5]) - 1) < 1e-6
            and (kind != "Torus" or abs(support[2] - (low if pocket else high)) < 1e-6)
            and math.isclose(row["area_mm2"], areas[kind], abs_tol=1e-6)
            and (kind != "Cylinder" or row["inward"] is pocket)
        ):
            raise ValueError("wrong drive support")
        for j, rim in zip((i, i + 1), row["rims"], strict=True):
            neighbor = (
                (order[i - 1] if j == i else order[i + 1]) if j in (1, 2) else "Plane"
            )
            if not (
                math.dist(rim["center_mm"], [*xy, depths[j]]) < 1e-6
                and abs(rim["radius_mm"] - radii[j]) < 1e-6
                and rim["neighbor"] == neighbor
            ):
                raise ValueError("wrong finish trim")
            if j != 3 and not math.isclose(
                rim["neighbor_area_mm2"],
                areas.get(neighbor, math.pi * radii[0] ** 2),
                abs_tol=1e-6,
            ):
                raise ValueError("interrupted finish support")
    probe = group["mill"]
    if probe["clear_mm3"] != 0 or not probe["overcut_mm3"] > 1:
        raise ValueError("unconfirmed cutter access")
    return [v["center_mm"][2] for v in group["Cylinder"]["rims"]]


def verify(request, measured, d, *, offset_um=25, size_delta=0):
    p = face_drive.Profile.read(d)
    if (
        type(offset_um) is not int
        or not 25 <= offset_um <= 30
        or not -0.005 <= size_delta <= 0.005
    ):
        raise ValueError("invalid finish challenge")
    face_drive.verify_motion(request, measured, finished=True, size_delta=size_delta)
    face_drive.verify_offsets(
        request, measured, d, finished=True, offset_um=offset_um, size_delta=size_delta
    )
    points = sorted(
        face_drive.centers(2 * d["pitch_radius"], d["holes"], d["phase"], shift=p.shift)
    )
    data = measured["finish"]
    if data["seated_overlap_mm3"] != [0, 0]:
        raise ValueError("seated interference")
    engagement = []
    for xy, hub, plate in zip(points, data["hub"], data["plate"], strict=True):
        a, b = verify_section(hub, xy, p, pocket=False, size_delta=size_delta)
        c, e = verify_section(plate, xy, p, pocket=True, size_delta=size_delta)
        engagement.append(min(b, e) - max(a, c))
    return min(engagement)
