"""Bounded search for a lug pair at 25 micrometres relative position error."""

import math
from dataclasses import asdict
from functools import lru_cache
from itertools import product

from ..program import number
from . import face_drive, lug_contact

TARGET = 0.025
STIFFNESS = (4375, 8750, 17500)
LIMITS = {
    "root_equivalent_mpa": 100,
    "projected_bearing_mpa": 80,
    "tear_out_mpa": 55,
    "reversal_deg": 0.5,
}


def check(
    profile,
    pcd,
    od,
    inner,
    holes,
    plate,
    thick,
    clearance,
    torque,
    factor,
    *,
    offset=TARGET,
    land_loss=0,
    mouth_loss=0,
    radial_error=0.005,
):
    """Use the same one-lug force, web allowances and compliance as the original."""
    radius = pcd / 2 - profile.shift
    args = {
        "offset": offset,
        "shift": profile.shift,
        "profile": profile,
        "radial_error": radial_error,
    }
    rigid = face_drive.demand(radius, torque, factor, **args)
    if not (
        0 <= number(land_loss) < rigid["engagement_mm"] and number(mouth_loss) >= 0
    ):
        raise ValueError("invalid edge allowance")
    if land_loss:
        rigid["engagement_mm"] -= land_loss
        rigid["projected_bearing_mpa"] = rigid["one_lug_force_n"] / (
            2
            * (profile.radius - rigid["radial_error_each_mm"])
            * rigid["engagement_mm"]
        )
    nearest = math.hypot(
        radius - pcd / 2 * math.cos(math.pi / holes),
        pcd / 2 * math.sin(math.pi / holes),
    )
    web = (
        min(od / 2 - radius, radius - inner, nearest - 2.25)
        - profile.radius
        - profile.gap
        - 0.06
        - mouth_loss
    )
    if web <= 0:
        raise ValueError("interrupted torque ligament")
    depth = min(thick - 0.08, rigid["engagement_mm"])
    floor = plate - profile.height - 0.4 - 0.08 - 0.05
    rigid.update(
        web_mm=web,
        floor_mm=floor,
        shank_margin_mm=clearance - rigid["station_shift_mm"],
        tear_out_mpa=rigid["one_lug_force_n"] / (2 * web * depth),
    )
    failures = [k for k, v in LIMITS.items() if rigid[k] > v]
    for k, minimum in (("web_mm", 2.5), ("floor_mm", 2), ("shank_margin_mm", 0.02)):
        if rigid[k] < minimum:
            failures.append(k)
    fit = face_drive.floating(radius, clearance, **args)
    if fit["status"] != "clear":
        failures.append("floating_fit")
    elastic = [
        lug_contact.challenge(
            radius, torque, factor, clearance, stiffness=k, land_loss=land_loss, **args
        )
        for k in STIFFNESS
    ]
    failures.extend(sorted({f for v in elastic for f in v["failures"]}))
    return {"loads": rigid, "floating": fit, "elastic": elastic, "failures": failures}


@lru_cache(maxsize=64, typed=True)
def _search(pcd, od, inner, holes, plate, thick, clearance, torque, factor):
    if not (
        36 <= number(pcd) <= 50
        and pcd + 12 <= number(od) <= pcd + 16
        and 0 < number(inner) < pcd / 2
        and type(holes) is int
        and holes in (4, 6)
        and 6 <= number(plate) <= 10
        and 4 <= number(thick) <= 8
        and 0 < number(clearance) < 1
        and 0 < number(torque) <= 50
        and 1 <= number(factor) <= 10
    ):
        raise ValueError("invalid search envelope")
    winner = None
    best = math.inf
    total = feasible = 0
    for size, step, microns in product(range(12, 20), range(-12, 9), range(40, 51)):
        total += 1
        profile = face_drive.Profile(size / 4, 3.4, microns / 1000, step / 4)
        radius = pcd / 2 - profile.shift
        if (
            min(od / 2 - radius, radius - inner)
            < profile.radius + profile.gap + 0.06 + 2.5
        ):
            continue
        if (
            4
            * math.degrees(math.asin((profile.gap + TARGET + 2 * 0.005) / (2 * radius)))
            > LIMITS["reversal_deg"]
        ):
            continue
        trial = check(
            profile, pcd, od, inner, holes, plate, thick, clearance, torque, factor
        )
        if trial["failures"]:
            continue
        feasible += 1
        loads = trial["loads"]
        score = max(
            *(loads[k] / v for k, v in LIMITS.items()),
            2.5 / loads["web_mm"],
            *(
                v["reversal_bound_deg"] / LIMITS["reversal_deg"]
                for v in trial["elastic"]
            ),
            *(1 - v["remaining_clearance_mm"] / clearance for v in trial["elastic"]),
        )
        if score < best:
            winner, best = profile, score
    return winner, total, feasible, best


def select(pattern, stack, diameter, inner, clearance, torque, factor):
    """Select within an explicit OD. No implicit enlargement of a user's flange."""
    winner, total, feasible, score = _search(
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
    if winner is None:
        raise ValueError("no 25 um profile in this envelope")
    return winner, {
        "selected": asdict(winner),
        "grid_size": total,
        "feasible": feasible,
        "utilization": score,
        "release": "HOLD",
        "manufacturing_qualified": False,
    }


def installed(joint, plate, torque, factor, *, offset=TARGET):
    d = joint["hardware_recipe"]["dimensions"]
    profile = face_drive.Profile.read(d)
    if profile is None:
        raise ValueError("expected a tolerance-sized drive")
    return check(
        profile,
        plate["pcd"],
        plate["od"],
        plate["id"] / 2,
        len(plate["holes"]),
        plate["thickness"],
        joint["stack"]["grip_mm"] - 2 * d["washer"] - plate["thickness"],
        joint["stack"]["min_radial_mm"],
        torque,
        factor,
        offset=offset,
    )


def envelope(joint, plate, torque, factor):
    """Fixed-design sweep. Record the first failed micrometre, never resize."""
    profile = face_drive.Profile.read(joint["hardware_recipe"]["dimensions"])
    target = installed(joint, plate, torque, factor)
    trials = {}
    for microns in range(15, 41):
        offset = microns / 1000
        if profile.gap - 0.01 - offset <= 1e-6:
            trials[str(microns)] = ["running_clearance"]
            continue
        result = installed(joint, plate, torque, factor, offset=offset)
        trials[str(microns)] = result["failures"]
    first = next((int(k) for k, v in trials.items() if v), None)
    return {"target": target, "failures_by_um": trials, "first_failed_um": first}


def balanced(couple, loads):
    return (
        couple["pairs"] == 300
        and couple["remaining_clearance_mm"] > 0
        and couple["worst"]["reversal_deg"]["reversal_deg"] <= LIMITS["reversal_deg"]
        and couple["worst"]["force_each_n"]["force_each_n"] <= loads["one_lug_force_n"]
    )


def paired(checks, accepted):
    def passes(name, um):
        row = checks[name]
        if row["envelope"]["failures_by_um"][str(um)]:
            return False
        if um != 25:
            return True
        return balanced(row["couple"], row["envelope"]["target"]["loads"])

    return {
        str(um): [
            i
            for i in accepted
            if all(passes(f"{i:02}-{label}", um) for label in ("nominal", "short"))
        ]
        for um in range(15, 41)
    }
