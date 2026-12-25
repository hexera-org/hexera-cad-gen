"""Synthetic flange preload windows. N, mm, MPa, N m. Not tightening instructions."""

import math
from dataclasses import asdict, dataclass

from ..program import number
from . import plate_sheet, thread


@dataclass(frozen=True)
class Policy:
    friction: float = 0.15
    scatter: float = 0.25
    loss: float = 0.10
    factor: float = 1.5
    tensile_limit_mpa: float = 300
    seat_limit_mpa: float = 100

    def __post_init__(self):
        for value in asdict(self).values():
            number(value)
        if not (
            0 < self.friction <= 1
            and 0 <= self.loss < 1
            and 0 <= self.scatter < 1
            and self.factor >= 1
            and min(self.tensile_limit_mpa, self.seat_limit_mpa) > 0
        ):
            raise ValueError("invalid clamp policy")


def pair_for(joint):
    d = joint["hardware_recipe"]["dimensions"]
    stacks = {(20, 3.2, 0.8): 9, (22, 5.2, 0.8): 12, (30, 5.5, 4.8): 12}
    stack = (d["length"], d["nut"], d["washer"])
    if stack not in stacks or any(
        d[k] != v
        for k, v in {
            "flats": 7,
            "head": 2.8,
            "shank": 2,
            "inner": 2.2 if "lug_inset" in d else 2.15,
        }.items()
    ):
        raise ValueError("unsupported hardware stack")
    projection = round(joint["stations"][0]["projection_mm"], 6)
    if not (
        1.08 <= projection <= 1.72
        and all(
            abs(row["projection_mm"] - projection) < 1e-5 for row in joint["stations"]
        )
    ):
        raise ValueError("inconsistent thread projection")
    return thread.Pair(
        length=d["length"],
        head=2.8,
        flats=7,
        shank=2,
        nut=d["nut"],
        projection=projection,
        pitch=0.7,
        turns=stacks[stack],
        depth=0.30,
        relief=0.08,
    )


def window(*, torque_nm, axial_n, radius_mm, count, core_mm2, seat_mm2, policy):
    """Symmetric bolt group. Bound unloading and bolt load separately, not as one equilibrium."""
    if (
        type(count) is not int
        or not 3 <= count <= 6
        or not all(
            number(v) > 0 for v in (torque_nm, axial_n, radius_mm, core_mm2, seat_mm2)
        )
    ):
        raise ValueError("invalid joint demand or section")
    p = policy
    opening = p.factor * axial_n / count
    shear = p.factor * torque_nm * 1000 / (radius_mm * count)
    retained = (1 - p.scatter) * (1 - p.loss)
    minimum = (opening + shear / p.friction) / retained
    ceilings = {
        "root_tension": core_mm2 * p.tensile_limit_mpa,
        "seat_pressure": seat_mm2 * p.seat_limit_mpa,
    }
    mode = min(ceilings, key=ceilings.get)
    maximum = (ceilings[mode] - opening) / (1 + p.scatter)
    remaining = max(0, retained * maximum - opening)
    return {
        "status": "feasible" if maximum >= minimum else "blocked",
        "minimum_target_per_bolt_n": minimum,
        "maximum_target_per_bolt_n": maximum,
        "window_width_n": maximum - minimum,
        "governing_ceiling": mode,
        "ceilings_n": ceilings,
        "factored_opening_per_bolt_n": opening,
        "factored_tangential_per_bolt_n": shear,
        "remaining_clamp_at_ceiling_n": remaining,
        "retained_fraction": retained,
        "minimum_friction_at_ceiling": shear / remaining if remaining else None,
        "max_service_torque_nm": remaining
        * p.friction
        * radius_mm
        * count
        / (1000 * p.factor),
        "policy": asdict(p),
        "manufacturing_qualified": False,
    }


def size_pattern(inputs, policy):
    """Find the first larger group that clears the model. Rebuild before giving credit."""
    window(**inputs, policy=policy)
    selected = None
    trials = []
    for n in range(inputs["count"] + 1, 7):
        result = window(**{**inputs, "count": n}, policy=policy)

        # The cross-pin spans X. Maximize the least distance to its centerline
        # over integer-degree rotations. This is not a substitute for STEP access.
        def separation(angle, count=n):
            return min(
                abs(math.sin(math.radians(angle) + math.tau * i / count))
                for i in range(count)
            )

        phase = max(range(360), key=lambda angle: round(separation(angle), 10))
        proposal = {"holes": n, "phase": phase}
        trials.append({**proposal, "window": result})
        if selected is None and result["status"] == "feasible":
            selected = proposal
    return {"selected": selected, "trials": trials, "manufacturing_qualified": False}


def screen(joint, installation, torque_nm, axial_n, policy):
    pair = pair_for(joint)
    plate = plate_sheet.dimensions(joint)
    holes = plate["holes"]
    radius = plate["pcd"] / 2
    seats = []
    for i, (hole, station) in enumerate(
        zip(holes, installation["stations"], strict=True)
    ):
        if abs(math.hypot(*hole[:2]) - radius) > 1e-5:
            raise ValueError("eccentric drill pattern")
        seats.extend([station["head_seat_mm2"], station["nut_seat_mm2"]])
        for a, b in [("hub", f"upper_{i}"), ("plate", f"lower_{i}")]:
            (row,) = [
                v for v in joint["assembly"]["pairs"] if set(v["parts"]) == {a, b}
            ]
            seats.append(row["seat"]["area_mm2"])
    if not all(number(v) > 0 for v in seats):
        raise ValueError("invalid bearing area")
    # Circular core common to every section of the synthetic external thread.
    core_radius = pair.major - pair.depth - pair.profile_error() - 0.015
    args = {
        "torque_nm": torque_nm,
        "axial_n": axial_n,
        "radius_mm": radius,
        "count": len(holes),
        "core_mm2": math.pi * core_radius**2,
        "seat_mm2": min(seats),
    }
    result = window(**args, policy=policy)
    return {
        "inputs": args,
        "window": result,
        "release": "HOLD",
        "manufacturing_qualified": False,
    }
