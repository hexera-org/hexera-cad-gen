"""Opposed integral torque lugs and blind sockets. Engineering screen, not a rating."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory

from ..program import number
from ..strict import key
from . import attachment, critic, journal, thread


def inset(pcd, relieved):
    return 1.0 if relieved and pcd == 36 else 1.5


def features(recipe, part, *, relieved=False):
    """Add matching features midway between the existing clocked holes."""
    d = recipe["dimensions"]
    if part not in ("hub", "plate") or d["holes"] not in (4, 6):
        raise ValueError("expected a four- or six-station flange")
    (member,) = [v for v in recipe["parts"] if v["name"] == part]
    hub = part == "hub"
    shift = inset(d["pcd"] if hub else 2 * d["pitch_radius"], relieved)
    d.update(
        lug_radius=4,
        lug_height=3,
        lug_gap=0.04,
        lug_bottom=0.4,
        lug_circle=f"=pcd/2-{shift}" if hub else f"=pitch_radius-{shift}",
        lug_angle="=phase-180/holes",
    )
    if relieved:
        d["lug_inset"] = shift
    if hub:
        member["bounds"][2] = "=-lug_height"
    else:
        if d["plate"] < 6 or d["plate_inner"] + 4.04 >= d["pitch_radius"] - shift:
            raise ValueError("insufficient socket stock")
        member["regions"][0]["shape"][-1] = "=lug_circle-lug_radius-lug_gap-0.1"
    for index in range(2):
        angle = f"lug_angle+{index * 180}"
        member["program"].append(
            {
                "op": "add" if hub else "cut",
                "id": f"drive_{index}",
                "shape": [
                    "z",
                    f"=lug_circle*cos({angle})",
                    f"=lug_circle*sin({angle})",
                    "=-lug_height" if hub else "=-lug_height-lug_bottom",
                    "=lug_height+0.2" if hub else "=lug_height+lug_bottom+0.2",
                    "$lug_radius" if hub else "=lug_radius+lug_gap",
                ],
            }
        )


def centers(pcd, holes, phase, *, shift=1.5):
    angle = math.radians(phase - 180 / holes)
    return [
        [sign * (pcd / 2 - shift) * fn(angle) for fn in (math.cos, math.sin)]
        for sign in (1, -1)
    ]


def lands(walls, points, *, pocket):
    journal.validate_walls(walls)
    radius, depth = (4.04, 3.4) if pocket else (4, 3)
    result = []
    for point in points:
        (w,) = [
            v
            for v in walls
            if v["axis"] == "z"
            and v["inward"] is pocket
            and abs(v["radius_mm"] - radius) < 1e-5
            and math.dist(v["rims_mm"][0], [*point, -depth]) < 1e-5
            and math.dist(v["rims_mm"][1], [*point, 0]) < 1e-5
        ]
        result.append(w)
    return result


def verify_motion(request, measured):
    if key(request) != measured["request_id"] or set(measured["controls"]) != {
        "-1",
        "1",
    }:
        raise ValueError("incomplete rotation controls")
    if not math.isclose(
        measured["removed_mm3"], 2 * math.pi * 4**2 * 3, abs_tol=1e-5, rel_tol=1e-7
    ):
        raise ValueError("unexpected removed volume")
    for sign, row in measured["controls"].items():
        for k, stroke in (("clear_deg", 0.02), ("stop_deg", 0.09)):
            expected = int(sign) * math.degrees(
                2 * math.asin(stroke / (2 * request["radius_mm"]))
            )
            if not math.isclose(row[k], expected, abs_tol=1e-9):
                raise ValueError("changed rotation probe")
        hits = row["individual_mm3"]
        if (
            row["clear_mm3"] != 0
            or row["bare_mm3"] != 0
            or len(hits) != 2
            or not all(math.isclose(v, lens(0.09), abs_tol=1e-5) for v in hits)
            or not math.isclose(
                row["locked_mm3"], math.fsum(hits), abs_tol=1e-5, rel_tol=1e-6
            )
        ):
            raise ValueError("unverified torque stop")


def inspect(folder, joint, digest):
    d = joint["hardware_recipe"]["dimensions"]
    raw = critic._artifact(folder, "assembly.step", 32 * 1024**2)
    if attachment.digest(raw) != digest:
        raise ValueError("changed threaded assembly")
    request = {
        "sha256": digest,
        "solids": len(joint["members"]),
        "radius_mm": d["pitch_radius"] - d.get("lug_inset", 1.5),
        "signatures": {
            k: joint["access"]["request"]["signatures"][k] for k in ("plate", "hub")
        },
    }
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "assembly.step").write_bytes(raw)
        measured = thread._worker(work, "cad.face_drive_worker", request, "face.json")
    verify_motion(request, measured)
    return {"request": request, "measured": measured}


def demand(
    radius,
    torque,
    factor,
    *,
    radial_error=0.005,
    offset=0.015,
    axial_error=0.05,
    shift=1.5,
):
    """Assume one lug takes the entire torque. Do not add friction capacity."""
    if not (
        10 <= number(radius) <= 25
        and number(shift) in (1, 1.5)
        and 0 < number(torque) <= 50
        and 1 <= number(factor) <= 10
        and all(0 <= number(x) <= 0.5 for x in (radial_error, offset, axial_error))
    ):
        raise ValueError("invalid lug policy or load")
    tight = 0.04 - 2 * radial_error - offset
    loose = 0.04 + 2 * radial_error + offset
    height = 3 - axial_error
    diameter = 8 - 2 * radial_error
    # Bound the tangential component of the contact normal for a prescribed
    # coaxial rotation, with combined axis/position error included in offset.
    if tight <= 1e-6 or 0.4 - 2 * axial_error <= 1e-6:
        raise ValueError("no guaranteed running or bottom clearance")
    angle = 2 * math.asin(loose / (2 * radius))
    tangential = math.cos(math.asin(offset / (tight + offset)) + angle / 2)
    force = 1000 * torque * factor / ((radius - offset) * tangential)
    shear = 4 * force / (math.pi * diameter**2)
    bending = 32 * force * (3 + axial_error) / (math.pi * diameter**3)
    return {
        "radial_error_each_mm": radial_error,
        "relative_offset_mm": offset,
        "axial_error_each_mm": axial_error,
        "tight_gap_mm": tight,
        "loose_gap_mm": loose,
        "bottom_gap_mm": 0.4 - 2 * axial_error,
        "engagement_mm": height,
        "reversal_deg": 2 * math.degrees(angle),
        "station_shift_mm": loose * (radius + shift) / radius,
        "one_lug_force_n": force,
        "shear_mpa": shear,
        "bending_mpa": bending,
        "root_equivalent_mpa": math.hypot(bending, math.sqrt(3) * shear),
        "projected_bearing_mpa": force / (diameter * height),
    }


def assess(joint, evidence, plate, torque, policy):
    request, measured = evidence["request"], evidence["measured"]
    verify_motion(request, measured)
    d = joint["hardware_recipe"]["dimensions"]
    shift = d.get("lug_inset", 1.5)
    if shift != inset(2 * d["pitch_radius"], "lug_inset" in d):
        raise ValueError("changed drive inset")
    points = centers(plate["pcd"], len(plate["holes"]), d["phase"], shift=shift)
    for part in ("plate", "hub"):
        lands(measured["walls"][part], points, pocket=part == "plate")
    (seat,) = [
        r["seat"]
        for r in joint["assembly"]["pairs"]
        if set(r["parts"]) == {"plate", "hub"}
    ]
    if (
        not math.isclose(measured["seat_mm2"], seat["area_mm2"], abs_tol=1e-5)
        or len(plate["pockets"]) != 2
    ):
        raise ValueError("changed seating face")
    radius = math.hypot(*points[0])
    if abs(radius - request["radius_mm"]) > 1e-5:
        raise ValueError("changed rotation radius")
    values = demand(radius, torque, policy.factor, shift=shift)
    if (
        floating(radius, joint["stack"]["min_radial_mm"], shift=shift)["status"]
        != "clear"
    ):
        raise ValueError("unverified floating bolt clearance")
    # Minimum web to any free edge or neighboring through hole. Use the
    # smaller of flange thickness and pocket engagement for two shear planes.
    web = (
        min(
            plate["od"] / 2 - radius,
            radius - plate["id"] / 2,
            *(math.dist(p, h[:2]) - h[2] / 2 for p in points for h in plate["holes"]),
        )
        - 4.04
        - 0.06
    )
    if web <= 0:
        raise ValueError("interrupted torque ligament")
    depth = min(
        values["engagement_mm"],
        joint["stack"]["grip_mm"] - 2 * d["washer"] - plate["thickness"] - 0.08,
    )
    if depth <= 0:
        raise ValueError("invalid flange stock")
    values.update(
        web_mm=web,
        tear_out_mpa=values["one_lug_force_n"] / (2 * web * depth),
        floor_mm=plate["thickness"] - 3.4 - 0.08 - values["axial_error_each_mm"],
        shank_margin_mm=joint["stack"]["min_radial_mm"] - values["station_shift_mm"],
    )
    limits = {
        "root_equivalent_mpa": 100,
        "projected_bearing_mpa": 80,
        "tear_out_mpa": 55,
        "reversal_deg": 0.5,
    }
    failures = [k for k, limit in limits.items() if values[k] > limit]
    for k, minimum in (("web_mm", 2.5), ("floor_mm", 2), ("shank_margin_mm", 0.02)):
        if values[k] < minimum:
            failures.append(k)
    return {
        "status": "blocked" if failures else "screen_pass",
        "failures": failures,
        "loads": values,
        "limits": limits,
        "friction_credit": 0,
        "release": "HOLD",
        "manufacturing_qualified": False,
    }


def floating(radius, clearance, *, radial_error=0.005, offset=0.015, shift=1.5):
    """Both opposed pockets must contain their lugs, even without a pilot.

    For a translation t and one lug's rotational displacement q, the other
    lug sees -q. Adding squared bounds on |t±q| gives |t|²+|q|² <= gap².
    Cauchy bounds a station's motion for every possible direction of t.
    """
    if not (
        10 <= number(radius) <= 25
        and number(clearance) > 0
        and number(shift) in (1, 1.5)
        and 0 <= number(radial_error) <= 0.1
        and 0 <= number(offset) <= 0.1
    ):
        raise ValueError("invalid fit challenge")
    gap = 0.04 + 2 * radial_error + offset
    tight = 0.04 - 2 * radial_error - offset
    station = gap * math.hypot(1, (radius + shift) / radius)
    reversal = math.degrees(4 * math.asin(gap / (2 * radius)))
    return {
        "status": "clear"
        if tight > 1e-6 and station < clearance - 1e-6 and reversal <= 0.5
        else "unverified",
        "tight_gap_mm": tight,
        "station_shift_bound_mm": station,
        "remaining_clearance_mm": clearance - station,
        "reversal_bound_deg": reversal,
        "radial_error_each_mm": radial_error,
        "relative_offset_mm": offset,
    }


def lens(stroke):
    """Volume beyond the pocket wall by subtracting two circular segments."""
    r, b = 4, 4.04
    if not 0 <= number(stroke) < b + r:
        raise ValueError("invalid rotation stroke")
    if stroke <= b - r:
        return 0.0
    x = (r * r - b * b + stroke * stroke) / (2 * stroke)
    return 3 * (
        r * r * math.acos(-x / r)
        - b * b * math.acos((stroke - x) / b)
        + stroke * math.sqrt(r * r - x * x)
    )
