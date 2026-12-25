"""Mechanical and process challenges beyond nominal STEP assembly fit."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory

from ..strict import key
from . import attachment, critic, face_drive, fit, thread


def mill_checks(rows, pocket):
    if len(rows) != 2:
        raise ValueError("missing mill orbit")
    reserves = []
    for row in rows:
        hub, plate = row["hub"], row["plate"]
        if (
            hub["shank_mm3"] != 0
            or fit.verdict(plate["center"], 0) != "clear"
            or not math.isclose(
                plate["outer_orbit_core_radius_mm"], max(0, pocket - 4), abs_tol=1e-6
            )
            or not math.isclose(
                plate["floor_core_radius_mm"], max(0, pocket - 3.8), abs_tol=1e-6
            )
            or not 2 < pocket < 5.6
        ):
            raise ValueError("unverified center clearing")
        for part in (hub, plate):
            short, long = part["holder"]
            if (
                short["reach_mm"] != 2
                or long["reach_mm"] != 12
                or not short["overlap_mm3"] > 1
            ):
                raise ValueError("missing holder control")
            gauge = {k: v for k, v in long.items() if k != "reach_mm"}
            if fit.verdict(gauge, 0) != "clear":
                raise ValueError("blocked holder")
            reserves.append(long["distance_mm"])
    return {
        "minimum_holder_clearance_mm": min(reserves),
        "outer_orbit_uncut_diameter_mm": 2 * max(0, pocket - 4),
        "outer_orbit_floor_core_diameter_mm": 2 * max(0, pocket - 3.8),
        "center_pass_clear": True,
        "cam_qualified": False,
    }


def verify(request, data):
    if key(request) != data["request_id"]:
        raise ValueError("unbound access results")
    minimum = {}
    for path in ("head", "shank", "straight"):
        checked = data[path]
        excluded = data["excluded_mm"][path]
        expected = set(request["signatures"]) - {"keeper"}
        if path != "straight":
            expected.remove("pin")
        if (
            set(checked) | set(excluded) != expected
            or set(checked) & set(excluded)
            or not {"hub", "shaft"} <= set(checked)
            or (path == "straight" and "pin" not in checked)
            or not all(math.isfinite(v) and v > 1e-6 for v in excluded.values())
            or not all(fit.verdict(v, 0) == "clear" for v in checked.values())
        ):
            raise ValueError("unverified installation path")
        minimum[path] = min(
            [x["distance_mm"] for x in checked.values()] + list(excluded.values())
        )
    if len(data["formed_mm3"]) != 2 or not all(v > 0.0001 for v in data["formed_mm3"]):
        raise ValueError("unverified formed retention")
    for angle, row in zip((-1, -0.30, 0, 0.30, 1), data["twist"], strict=True):
        if row["angle_deg"] != angle or not (
            row["overlap_mm3"] > 0.0001 if abs(angle) == 1 else row["overlap_mm3"] == 0
        ):
            raise ValueError("unverified shaft rotation bracket")
    (outer,) = [v for v in data["shaft"] if v["axis"] == "z" and v["inner"] is False]
    (bore,) = [v for v in data["shaft"] if v["axis"] == "x" and v["inner"] is True]
    (stem,) = [
        v
        for v in data["pin"]
        if v["axis"] == "x"
        and not v["inner"]
        and abs(v["diameter"] - data["stem_mm"]) < 1e-6
    ]
    (hole,) = [v for v in data["pin"] if v["axis"] == "y" and v["inner"]]
    if (
        bore != data["cross"]
        or math.dist(outer["center"], [0, 0]) > 1e-6
        or math.dist(bore["center"], stem["center"]) > 1e-6
        or abs(stem["center"][0]) > 1e-6
        or math.dist(hole["center"], data["wire"]["center"]) > 1e-6
    ):
        raise ValueError("misaligned shaft, pin or wire")
    # A point on the shaft cannot move more than this chord. If it is
    # smaller than the cross-bore radial clearance the whole arc is clear.
    clearance = (data["cross"]["diameter"] - data["stem_mm"]) / 2
    if not clearance > outer["diameter"] * math.sin(math.radians(0.30) / 2) + 1e-5:
        raise ValueError("continuous pin clearance not proven")
    gap = fit.validate_distance(data["keeper_hub"])
    return {
        "clearances_mm": minimum,
        "keeper_hub_mm": gap,
        "formed_straight_insertion": "blocked",
        "in_place_forming": "unqualified",
        "fixed_pin_free_arc_deg": 0.60,
        "whole_drive_half_degree": "blocked",
        "mill": mill_checks(data["mill"], request["plate_radius"]),
    }


def inspect(folder, installed, dims, profile):
    raw = critic._artifact(folder, "assembly.step", 32 * 1024**2)
    if attachment.digest(raw) != installed["sha256"]:
        raise ValueError("changed installation")
    req = {
        "sha256": installed["sha256"],
        "signatures": installed["signatures"],
        "barrel": dims["hub"],
        "head": dims["head"],
        "tail": dims["tail"],
        "hub_radius": profile.radius,
        "plate_radius": profile.radius + profile.gap,
        "centers": face_drive.centers(
            dims["pcd"], dims["holes"], dims["phase"], shift=profile.shift
        ),
    }
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "assembly.step").write_bytes(raw)
        data = thread._worker(root, "cad.design_review_worker", req, "design.json")
    return {"measurements": data, "request": req, **verify(req, data)}
