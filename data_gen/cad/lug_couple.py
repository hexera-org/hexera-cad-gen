"""Free-in-plane plate under pure torque: solve both unilateral contact reactions."""

import math
from itertools import product

from ..program import number
from . import lug_contact


def equilibrium(
    radius, moment, offsets, sizes, stiffness, *, profile=None, land_loss=0
):
    """Frame along lug centers. Solve the loaded branch, no pilot reaction."""
    if (
        not 10 <= number(radius) <= (29 if profile else 25)
        or type(moment) not in (int, float)
        or not 0 < abs(moment) <= 500000
    ):
        raise ValueError("invalid face moment")
    a, b = offsets
    if not all(
        type(v) in (int, float, complex)
        and math.isfinite(abs(v))
        and abs(v) <= (0.02500001 if profile else 0.01500001)
        for v in offsets
    ):
        raise ValueError("invalid pocket location")
    if len(sizes) != 2 or not all(abs(number(x)) <= 0.005 for x in sizes):
        raise ValueError("invalid lug size error")
    # Each coupled size corner moves the opposing pocket radius the other way.
    nominal, gap, height = (
        (profile.radius, profile.gap, profile.height) if profile else (4, 0.04, 3)
    )
    if not 0 <= number(land_loss) < height - 0.05:
        raise ValueError("no straight engagement")
    radii = [nominal + x for x in sizes]
    gaps = [gap - 2 * x for x in sizes]
    sign = math.copysign(1, moment)

    def state(angle):
        rotation = complex(math.cos(angle), sign * math.sin(angle))
        q = radius * (rotation - 1)
        span = 2 * q - a + b
        normal = span / abs(span)
        arm = sign * radius * (normal * rotation.conjugate()).imag
        if arm <= 0:
            raise ValueError("no opposing contact couple")
        force = abs(moment) / (2 * arm)
        travel = []
        pressure = []
        for r, g in zip(radii, gaps, strict=True):
            s = lug_contact.solve(force, g, r, height - 0.05 - land_loss, stiffness)
            bending = force * (height + 0.05) ** 3 / (3 * 70000 * math.pi * r**4 / 4)
            travel.append(s + bending)
            pressure.append((s - g) * stiffness)
        return abs(span) - sum(travel), rotation, normal, force, travel, max(pressure)

    # First zero-force double contact: the distance from R*exp(i*angle)
    # to the offset half-span equals the mean radial gap.
    center = radius + (a - b) / 2
    chord = math.sqrt((sum(gaps) / 2) ** 2 - (abs(center) - radius) ** 2)
    lo = sign * math.atan2(center.imag, center.real) + 2 * math.asin(
        chord / (2 * math.sqrt(radius * abs(center)))
    )
    hi = 2 * math.asin(0.2 / (2 * radius))
    if not state(lo)[0] < 0 < state(hi)[0]:
        raise ValueError("unbracketed contact couple")
    for _ in range(35):
        mid = (lo + hi) / 2
        if state(mid)[0] > 0:
            hi = mid
        else:
            lo = mid
    error, rotation, normal, force, travel, peak = state(hi)
    translation = (a + b + (travel[0] - travel[1]) * normal) / 2
    q = radius * (rotation - 1)
    # Independent compatibility and moment residuals in world coordinates.
    contact_a = (translation + q - a) / travel[0]
    contact_b = (translation - q - b) / travel[1]
    restored = radius * force * ((contact_a - contact_b) * rotation.conjugate()).imag
    if (
        abs(error) > 1e-8
        or abs(contact_a + contact_b) > 1e-7
        or not math.isclose(restored, moment, rel_tol=1e-7)
    ):
        raise ValueError("unbalanced face drive")
    return {
        "angle_deg": sign * math.degrees(hi),
        "translation_mm": [translation.real, translation.imag],
        "force_each_n": force,
        "peak_pressure_mpa": peak,
        "moment_nmm": restored,
    }


def sweep(radius, torque, factor, clearance, shift, *, profile=None, land_loss=0):
    """Selected differential and common position errors, not a tolerance proof."""
    if not (
        0 < number(torque) <= 50
        and 1 <= number(factor) <= 10
        and 0 < number(clearance) < 1
        and (number(shift) == profile.shift if profile else number(shift) in (1, 1.5))
    ):
        raise ValueError("invalid couple challenge")
    offsets = (0j, 0.015 + 0j, -0.015 + 0j, 0.015j, -0.015j)
    if profile:
        offsets = (0j, 0.025 + 0j, -0.025 + 0j, 0.025j, -0.025j)
    rows = []
    for k, loc, sizes in product(
        (4375, 8750, 17500),
        product(offsets, repeat=2),
        product((-0.005, 0.005), repeat=2),
    ):
        cases = [
            equilibrium(
                radius,
                s * 1000 * torque * factor,
                loc,
                sizes,
                k,
                profile=profile,
                land_loss=land_loss,
            )
            for s in (-1, 1)
        ]
        rows.append(
            {
                "stiffness": k,
                "offsets_mm": [[v.real, v.imag] for v in loc],
                "size_errors_mm": list(sizes),
                "reversal_deg": cases[1]["angle_deg"] - cases[0]["angle_deg"],
                "station_shift_mm": max(
                    math.hypot(*c["translation_mm"])
                    + 2
                    * (radius + shift)
                    * math.sin(math.radians(abs(c["angle_deg"])) / 2)
                    for c in cases
                ),
                "peak_pressure_mpa": max(c["peak_pressure_mpa"] for c in cases),
                "force_each_n": max(c["force_each_n"] for c in cases),
            }
        )
    worst = {
        field: max(rows, key=lambda v: v[field])
        for field in (
            "reversal_deg",
            "station_shift_mm",
            "peak_pressure_mpa",
            "force_each_n",
        )
    }
    return {
        "pairs": len(rows),
        "worst": worst,
        "remaining_clearance_mm": clearance
        - worst["station_shift_mm"]["station_shift_mm"],
        "release": "HOLD",
        "manufacturing_qualified": False,
    }
