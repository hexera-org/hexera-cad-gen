"""Opposed integral torque lugs and blind sockets. Engineering screen, not a rating."""

import math
from dataclasses import asdict, dataclass
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from ..program import number
from ..strict import key
from . import attachment, critic, journal, thread


@dataclass(frozen=True)
class Profile:
    """A tolerance-study alternative; baseline geometry is not reinterpreted."""

    radius: float
    height: float
    gap: float
    shift: float

    def __post_init__(self):
        if not (
            3 <= number(self.radius) <= 5
            and 2.5 <= number(self.height) <= 3.4
            and 0.04 <= number(self.gap) <= 0.05
            and -4 <= number(self.shift) <= 2
        ):
            raise ValueError("unsupported lug profile")

    @classmethod
    def read(cls, d):
        if "lug_target_um" not in d:
            return None
        if d["lug_target_um"] != 25 or d["lug_bottom"] != 0.4:
            raise ValueError("unexpected tolerance target")
        return cls(d["lug_radius"], d["lug_height"], d["lug_gap"], d["lug_inset"])


def inset(pcd, relieved):
    return 1.0 if relieved and pcd == 36 else 1.5


def features(recipe, part, *, relieved=False, profile=None):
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
    if profile is not None:
        if not relieved or not isinstance(profile, Profile):
            raise ValueError("sized lugs require relieved rings")
        shift = profile.shift
        d.update(
            lug_radius=profile.radius,
            lug_height=profile.height,
            lug_gap=profile.gap,
            lug_inset=shift,
            lug_target_um=25,
            lug_circle="=pcd/2-lug_inset" if hub else "=pitch_radius-lug_inset",
        )
    if hub:
        member["bounds"][2] = "=-lug_height"
    else:
        if (
            d["plate"] < 6
            or d["plate_inner"] + d["lug_radius"] + d["lug_gap"]
            >= d["pitch_radius"] - shift
        ):
            raise ValueError("insufficient socket stock")
        member["regions"][0]["shape"][-1] = (
            "=pitch_radius-bore-0.1"
            if d["lug_radius"] + d["lug_gap"] + shift < d["bore"]
            else "=lug_circle-lug_radius-lug_gap-0.1"
        )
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


def lands(walls, points, *, pocket, profile=None):
    journal.validate_walls(walls)
    radius, depth = (4.04, 3.4) if pocket else (4, 3)
    if profile is not None:
        radius = profile.radius + (profile.gap if pocket else 0)
        depth = profile.height + (0.4 if pocket else 0)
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


def verify_motion(request, measured, *, finished=False, size_delta=0):
    profile = Profile(**request["profile"]) if "profile" in request else None
    radius, height = (profile.radius, profile.height) if profile else (4, 3)
    volume = math.pi * radius**2 * height
    model = lens
    if finished:
        from . import lug_finish

        if (
            not profile
            or not request.get("finished")
            or request.get("size_delta_mm", 0) != size_delta
        ):
            raise ValueError("missing finish controls")
        radius += size_delta
        volume = math.pi * radius**2 * height + lug_finish.delta(radius, False)
        model = partial(lug_finish.overlap, size_delta=size_delta)
    if key(request) != measured["request_id"] or set(measured["controls"]) != {
        "-1",
        "1",
    }:
        raise ValueError("incomplete rotation controls")
    if not math.isclose(
        measured["removed_mm3"],
        2 * volume,
        abs_tol=1e-5,
        rel_tol=1e-7,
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
            or not all(
                math.isclose(v, model(0.09, profile), abs_tol=1e-5) for v in hits
            )
            or not math.isclose(
                row["locked_mm3"], math.fsum(hits), abs_tol=1e-5, rel_tol=1e-6
            )
        ):
            raise ValueError("unverified torque stop")


def inspect(folder, joint, digest, *, offset_controls=False):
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
    profile = Profile.read(d)
    if profile:
        request["profile"] = asdict(profile)
    if offset_controls:
        request["offset_controls"] = True
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "assembly.step").write_bytes(raw)
        measured = thread._worker(work, "cad.face_drive_worker", request, "face.json")
    verify_motion(request, measured)
    if offset_controls:
        verify_offsets(request, measured, d)
    return {"request": request, "measured": measured}


def verify_offsets(
    request, measured, dimensions, *, finished=False, offset_um=25, size_delta=0
):
    model = lens
    if finished:
        from . import lug_finish

        if not request.get("finished"):
            raise ValueError("missing finish controls")
        model = partial(lug_finish.overlap, size_delta=size_delta)
    profile = Profile.read(dimensions)
    if (
        not profile
        or request.get("offset_um", 25) != offset_um
        or request.get("size_delta_mm", 0) != size_delta
        or request.get("offset_controls") is not True
        or key(request) != measured["request_id"]
        or request.get("profile") != asdict(profile)
    ):
        raise ValueError("unbound displaced controls")
    radius = dimensions["pitch_radius"] - profile.shift
    if abs(request["radius_mm"] - radius) > 1e-6:
        raise ValueError("different offset arm")
    points = centers(
        2 * dimensions["pitch_radius"],
        dimensions["holes"],
        dimensions["phase"],
        shift=profile.shift,
    )
    remaining = list(measured["displaced"])
    offset = offset_um / 1000
    for xy in points:
        for dx, dy in ((offset, 0), (-offset, 0), (0, offset), (0, -offset)):
            (row,) = [
                v
                for v in remaining
                if math.dist(v["center_mm"], xy) < 1e-5 and v["offset_mm"] == [dx, dy]
            ]
            remaining.remove(row)
            for stroke, volume in zip(
                (-0.09, 0, 0.09), row["overlap_mm3"], strict=True
            ):
                angle = 2 * math.asin(stroke / (2 * radius))
                delta = complex(*xy) * (
                    complex(math.cos(angle), math.sin(angle)) - 1
                ) + complex(dx, dy)
                expected = model(abs(delta), profile)
                if not math.isclose(volume, expected, abs_tol=1e-5) or (
                    volume != 0 if stroke == 0 else volume <= 0.001
                ):
                    raise ValueError("incorrect displaced interference")
    if remaining:
        raise ValueError("unexpected displaced samples")


def demand(
    radius,
    torque,
    factor,
    *,
    radial_error=0.005,
    offset=0.015,
    axial_error=0.05,
    shift=1.5,
    profile=None,
):
    """Assume one lug takes the entire torque. Do not add friction capacity."""
    if not (
        10 <= number(radius) <= (29 if profile else 25)
        and (number(shift) == profile.shift if profile else number(shift) in (1, 1.5))
        and 0 < number(torque) <= 50
        and 1 <= number(factor) <= 10
        and all(0 <= number(x) <= 0.5 for x in (radial_error, offset, axial_error))
    ):
        raise ValueError("invalid lug policy or load")
    gap, projection, r = (
        (profile.gap, profile.height, profile.radius) if profile else (0.04, 3, 4)
    )
    tight = gap - 2 * radial_error - offset
    loose = gap + 2 * radial_error + offset
    height = projection - axial_error
    diameter = 2 * r - 2 * radial_error
    # Bound the tangential component of the contact normal for a prescribed
    # coaxial rotation, with combined axis/position error included in offset.
    if tight <= 1e-6 or 0.4 - 2 * axial_error <= 1e-6:
        raise ValueError("no guaranteed running or bottom clearance")
    angle = 2 * math.asin(loose / (2 * radius))
    tangential = math.cos(math.asin(offset / (tight + offset)) + angle / 2)
    if tangential <= 0:
        raise ValueError("no tangential capacity")
    force = 1000 * torque * factor / ((radius - offset) * tangential)
    shear = 4 * force / (math.pi * diameter**2)
    bending = 32 * force * (projection + axial_error) / (math.pi * diameter**3)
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
    profile = Profile.read(d)
    if profile and request.get("profile") != asdict(profile):
        raise ValueError("different drive profile")
    if not profile and (
        "profile" in request or shift != inset(2 * d["pitch_radius"], "lug_inset" in d)
    ):
        raise ValueError("changed drive inset")
    points = centers(plate["pcd"], len(plate["holes"]), d["phase"], shift=shift)
    for part in ("plate", "hub"):
        lands(measured["walls"][part], points, pocket=part == "plate", profile=profile)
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
    offset = 0.025 if profile else 0.015
    values = demand(
        radius, torque, policy.factor, shift=shift, profile=profile, offset=offset
    )
    if (
        floating(
            radius,
            joint["stack"]["min_radial_mm"],
            shift=shift,
            profile=profile,
            offset=offset,
        )["status"]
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
        - (profile.radius + profile.gap if profile else 4.04)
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
        floor_mm=plate["thickness"]
        - (profile.height + 0.4 if profile else 3.4)
        - 0.08
        - values["axial_error_each_mm"],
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


def floating(
    radius, clearance, *, radial_error=0.005, offset=0.015, shift=1.5, profile=None
):
    """Both opposed pockets must contain their lugs, even without a pilot.

    For a translation t and one lug's rotational displacement q, the other
    lug sees -q. Adding squared bounds on |t±q| gives |t|²+|q|² <= gap².
    Cauchy bounds a station's motion for every possible direction of t.
    """
    if not (
        10 <= number(radius) <= (29 if profile else 25)
        and number(clearance) > 0
        and (number(shift) == profile.shift if profile else number(shift) in (1, 1.5))
        and 0 <= number(radial_error) <= 0.1
        and 0 <= number(offset) <= 0.1
    ):
        raise ValueError("invalid fit challenge")
    nominal = profile.gap if profile else 0.04
    gap = nominal + 2 * radial_error + offset
    tight = nominal - 2 * radial_error - offset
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


def lens(stroke, profile=None):
    """Volume beyond the pocket wall by subtracting two circular segments."""
    r, b, h = (
        (profile.radius, profile.radius + profile.gap, profile.height)
        if profile
        else (4, 4.04, 3)
    )
    if not 0 <= number(stroke) < b + r:
        raise ValueError("invalid rotation stroke")
    if stroke <= b - r:
        return 0.0
    x = (r * r - b * b + stroke * stroke) / (2 * stroke)
    return h * (
        r * r * math.acos(-x / r)
        - b * b * math.acos((stroke - x) / b)
        + stroke * math.sqrt(r * r - x * x)
    )
