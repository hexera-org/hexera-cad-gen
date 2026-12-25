"""Screen the verified synthetic helix and a concentric, preloaded spring stack."""

import math
from dataclasses import asdict, dataclass

from ..program import number
from . import clamp, face_friction, plate_sheet, thread


@dataclass(frozen=True)
class Policy:
    bolt_modulus_mpa: float
    member_modulus_mpa: float
    bolt_shear_mpa: float
    nut_shear_mpa: float
    flank_pressure_mpa: float
    peak_factor: float
    settlement_mm: float

    def __post_init__(self):
        for name, value in asdict(self).items():
            if (
                type(value) not in (int, float)
                or not 0 <= value <= 1e6
                or (not value and name != "settlement_mm")
            ):
                raise ValueError("invalid strength assumption")
        if (
            not 1000 <= min(self.bolt_modulus_mpa, self.member_modulus_mpa)
            or self.peak_factor < 1
            or self.settlement_mm > 1
        ):
            raise ValueError("invalid load sharing or settlement")


def sections(pair, nut_error, policy):
    """Idealized cylindrical strip planes, using one loaded flank per pitch."""
    # Shrink external thread, enlarge internal thread. Both mating surfaces
    # move away from one another. Discard half a pitch at each nut end.
    error = pair.profile_error() + 0.015
    outer = pair.major - error
    inner = pair.major - pair.depth + pair.relief + error
    length = pair.nut - number(nut_error) - pair.pitch
    if nut_error < 0 or not 0 < inner < outer or length < pair.pitch:
        raise ValueError("no usable engagement")
    # On the external tooth at the internal crest, and conversely, the
    # material arc is one flat plus a fraction of each of the two ramps.
    fraction = 0.25 + 0.5 * (outer - inner) / pair.depth
    areas = {
        "bolt_strip": math.tau * inner * fraction * length,
        "nut_strip": math.tau * outer * fraction * length,
        "flank_pressure": math.pi * (outer**2 - inner**2) * length / pair.pitch,
    }
    limits = {
        "bolt_strip": policy.bolt_shear_mpa,
        "nut_strip": policy.nut_shear_mpa,
        "flank_pressure": policy.flank_pressure_mpa,
    }
    return {
        "engagement_mm": length,
        "credited_turns": length / pair.pitch,
        "bolt_shear_radius_mm": inner,
        "nut_shear_radius_mm": outer,
        "material_fraction": fraction,
        "areas_mm2": areas,
        "ceilings_n": {k: v * limits[k] / policy.peak_factor for k, v in areas.items()},
    }


def springs(pair, grip, core, seat, land, washer, policy):
    """Series compliances for the grip and for the bolt to mid-nut."""
    plain = pair.length - pair.thread_end
    threaded = grip - plain + pair.nut / 2
    if not (0 < plain < grip and 0 < 2 * washer < grip and min(core, seat, land) > 0):
        raise ValueError("invalid spring stack")
    bolt = policy.bolt_modulus_mpa / (
        plain / (math.pi * pair.shank**2) + threaded / core
    )
    members = 1 / (
        (grip - 2 * washer) / (land * policy.member_modulus_mpa)
        + 2 * washer / (seat * policy.bolt_modulus_mpa)
    )
    ratio = bolt / (bolt + members)
    return {
        "bolt_n_mm": bolt,
        "members_n_mm": members,
        "bolt_share": ratio,
        "settlement_loss_n": policy.settlement_mm * ratio * members,
    }


def evaluate(window, geometry, spring, policy):
    """Intersect the spring model with the earlier independent opening bounds."""
    p = window["policy"]
    opening = window["factored_opening_per_bolt_n"]
    demand = window["factored_tangential_per_bolt_n"] / p["friction"]
    share = spring["bolt_share"]
    retained = window["retained_fraction"]
    ceilings = {**window["ceilings_n"], **geometry["ceilings_n"]}
    mode = min(ceilings, key=ceilings.get)
    high = min(
        window["maximum_target_per_bolt_n"],
        (ceilings[mode] - share * opening) / (1 + p["scatter"]),
    )
    minimum_clamp = (1 - share) * opening + demand
    low = max(
        window["minimum_target_per_bolt_n"],
        (minimum_clamp + spring["settlement_loss_n"]) / retained,
    )
    residual = max(0, high) * retained - spring["settlement_loss_n"]
    return {
        "status": "feasible" if high >= low else "blocked",
        "ceilings_n": ceilings,
        "weakest_section": mode,
        "minimum_target_per_bolt_n": low,
        "maximum_target_per_bolt_n": high,
        "window_width_n": high - low,
        "added_bolt_load_n": share * opening,
        "member_unloading_n": (1 - share) * opening,
        "separation_load_at_ceiling_n": max(0, residual) / (1 - share),
        "slip_reserve_at_ceiling_n": max(0, residual - (1 - share) * opening)
        * p["friction"]
        - window["factored_tangential_per_bolt_n"],
        "settlement_budget_mm": max(0, high * retained - minimum_clamp)
        / (share * spring["members_n_mm"]),
        "required_section_capacity_n": low * (1 + p["scatter"]) + share * opening,
        "peak_factor": policy.peak_factor,
    }


def retention(rating, window):
    """Only axial retention after torque take-up; not a frictional no-slip pass."""
    opening = window["factored_opening_per_bolt_n"]
    retained = window["retained_fraction"]
    # Require residual compression at least equal to the factored opening
    # force, on top of settlement and the full external unloading bound.
    loss = max(m["spring"]["settlement_loss_n"] for m in rating["models"].values())
    low = (2 * opening + loss) / retained
    high = rating["maximum_target_per_bolt_n"]
    return {
        "minimum_target_per_bolt_n": low,
        "maximum_target_per_bolt_n": high,
        "window_width_n": high - low,
        "residual_floor_n": opening,
        "status": "feasible" if high >= low else "blocked",
        "manufacturing_qualified": False,
        "release": "HOLD",
    }


def screen(joint, installation, torque, axial, preload, policy):
    pair = clamp.pair_for(joint)
    plate = plate_sheet.dimensions(joint)
    record = clamp.screen(joint, installation, torque, axial, preload)
    face = face_friction.compare(joint, record, preload)
    data = record["inputs"]
    grip = pair.length - pair.nut - pair.projection
    washer = joint["assumptions"]["washer"]
    if (
        abs(grip - joint["stack"]["grip_mm"]) > 1e-5
        or joint["assumptions"]["nut_error"] != 0.04
        or joint["hardware_recipe"]["dimensions"]["washer"] != washer
        or installation["solids"] != 5 + 4 * data["count"]
    ):
        raise ValueError("changed stack assumptions")
    land = []
    for i, station in enumerate(installation["stations"]):
        thread.validate_controls(pair, station["controls"])
        for kind in thread.MEMBERS:
            rows = station[kind]
            spans = math.ceil(
                (pair.nut if kind == "nut" else pair.thread_end) / pair.pitch * 16
            )
            if [r["quarter"] for r in rows] != list(range(4)) or not all(
                abs(r["signed_lead_mm"] - pair.pitch) < 1e-6
                and r["spans"] == spans
                and r["samples"] == 13 * (3 * spans + 1)
                and 0 <= r["max_error_mm"] < 1e-7 / 36
                for r in rows
            ):
                raise ValueError("unverified thread engagement")
        upper, lower = (
            joint["members"][f"{side}_{i}"]["bounds"][2::3]
            for side in ("upper", "lower")
        )
        nut = joint["members"][f"nut_{i}"]["bounds"][2::3]
        tip = joint["members"][f"bolt_{i}"]["bounds"][2]
        if (
            max(
                abs(nut[1] - nut[0] - pair.nut),
                abs(nut[1] - lower[0]),
                abs(nut[0] - tip - pair.projection),
                abs(upper[1] - tip - pair.length),
                abs(upper[1] - lower[0] - grip),
                abs(lower[1] + plate["thickness"]),
                abs(upper[1] - upper[0] - washer),
                abs(lower[1] - lower[0] - washer),
            )
            > 1e-5
        ):
            raise ValueError("changed bearing stack")
        for a, b in (("hub", f"upper_{i}"), ("plate", f"lower_{i}")):
            (contact,) = [
                r for r in joint["assembly"]["pairs"] if set(r["parts"]) == {a, b}
            ]
            land.append(contact["seat"]["area_mm2"])
    geometry = sections(pair, joint["assumptions"]["nut_error"], policy)
    models = {}
    for name, area in (("seat", data["seat_mm2"]), ("washer_land", min(land))):
        spring = springs(
            pair, grip, data["core_mm2"], data["seat_mm2"], area, washer, policy
        )
        for arm, w in (("bolt_circle", record["window"]), ("face", face["window"])):
            models[f"{name}_{arm}"] = {
                "spring": spring,
                "area_mm2": area,
                **evaluate(w, geometry, spring, policy),
            }
    low = max(m["minimum_target_per_bolt_n"] for m in models.values())
    high = min(m["maximum_target_per_bolt_n"] for m in models.values())
    return {
        "status": "feasible" if low <= high else "blocked",
        "policy": asdict(policy),
        "thread": geometry,
        "models": models,
        "minimum_target_per_bolt_n": low,
        "maximum_target_per_bolt_n": high,
        "window_width_n": high - low,
        "release": "HOLD",
        "manufacturing_qualified": False,
    }
