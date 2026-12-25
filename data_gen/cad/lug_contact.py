"""Sensitivity of the face drive to compliant contact. Not a material rating."""

import math

from ..program import number
from . import face_drive


def reaction(displacement, gap, radius, height, stiffness):
    """Integrate k*max(0, displacement*cos(theta)-gap) along a circular wall."""
    if (
        not all(number(v) > 0 for v in (gap, radius, height))
        or not 0 <= number(displacement) <= radius
    ):
        raise ValueError("invalid contact geometry")
    if type(stiffness) not in (float, int) or not 0 < stiffness <= 1e6:
        raise ValueError("invalid radial foundation")
    if displacement <= gap:
        return 0.0
    half = math.acos(gap / displacement)
    return stiffness * radius * height * (displacement * half - gap * math.sin(half))


def solve(force, gap, radius, height, stiffness):
    """Invert the monotonic reaction curve on the small-displacement branch."""
    low, high = gap, 0.1 * radius
    if not 0 < number(force) < reaction(high, gap, radius, height, stiffness):
        raise ValueError("contact outside small-motion range")
    for _ in range(60):
        mid = (low + high) / 2
        if reaction(mid, gap, radius, height, stiffness) < force:
            low = mid
        else:
            high = mid
    if not math.isclose(
        reaction(high, gap, radius, height, stiffness), force, rel_tol=1e-9
    ):
        raise ValueError("unresolved contact equilibrium")
    return high


def challenge(
    radius,
    torque,
    factor,
    clearance,
    *,
    stiffness,
    offset=0.015,
    shift=1.5,
    profile=None,
    land_loss=0,
    radial_error=0.005,
):
    """One-lug load, two geometric constraints. No friction or equal-share credit."""
    if not 0 < number(clearance) < 1:
        raise ValueError("invalid bolt clearance")
    rigid = face_drive.demand(
        radius,
        torque,
        factor,
        offset=offset,
        shift=shift,
        profile=profile,
        radial_error=radial_error,
    )
    gap = rigid["loose_gap_mm"] - offset
    r = (profile.radius if profile else 4) - rigid["radial_error_each_mm"]
    if not 0 <= number(land_loss) < rigid["engagement_mm"]:
        raise ValueError("no straight engagement")
    height = rigid["engagement_mm"] - land_loss
    force = rigid["one_lug_force_n"]
    delta = solve(force, gap, r, height, stiffness)
    # Additional free-end bending of a circular cantilever under a tip load.
    # This is separate from the radial wall springs; there is no FE mesh.
    length = (profile.height if profile else 3) + rigid["axial_error_each_mm"]
    bending = force * length**3 / (3 * 70000 * math.pi * r**4 / 4)
    travel = delta + offset + bending
    reversal = 4 * math.degrees(math.asin(travel / (2 * radius)))
    residual = clearance - travel * math.hypot(1, (radius + shift) / radius)
    failures = []
    if residual <= 0:
        failures.append("bolt_clearance_not_proven")
    if reversal > 0.5:
        failures.append("reversal_bound")
    return {
        "stiffness_mpa_per_mm": stiffness,
        "contact_deflection_mm": delta - gap,
        "cantilever_mm": bending,
        "peak_pressure_mpa": stiffness * (delta - gap),
        "remaining_clearance_mm": residual,
        "reversal_bound_deg": reversal,
        "failures": failures,
        "release": "HOLD",
        "manufacturing_qualified": False,
    }
