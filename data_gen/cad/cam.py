"""Geometric contact of a Z-axis eccentric annulus and a +Y roller follower."""

import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from ..isolation import ENV, kernel
from ..program import number
from ..strict import key, loads
from . import attachment, critic, edits, fit, recipes

EPS = 1e-6
SAMPLES = 24
RELEASE = 0.1


def contract(rule):
    if not isinstance(rule, dict) or set(rule) != {
        "stroke_mm",
        "max_pressure_deg",
        "minimum_web_mm",
        "minimum_overlap_mm",
        "guide_y_mm",
    }:
        raise ValueError("invalid cam contract")
    for name in ("stroke_mm", "guide_y_mm"):
        span = rule[name]
        if (
            not isinstance(span, list)
            or len(span) != 2
            or not number(span[0]) < number(span[1])
        ):
            raise ValueError("invalid cam limits")
    if (
        rule["stroke_mm"][0] <= EPS
        or not 0 < number(rule["max_pressure_deg"]) < 90
        or number(rule["minimum_web_mm"]) <= EPS
        or number(rule["minimum_overlap_mm"]) <= EPS
    ):
        raise ValueError("invalid cam requirements")
    return rule


def _validate(body):
    if not isinstance(body, dict) or set(body) != {
        "center_mm",
        "bore_mm",
        "z_mm",
        "radius_mm",
        "bore_radius_mm",
        "volume_mm3",
    }:
        raise ValueError("invalid annulus")
    for name in ("center_mm", "bore_mm", "z_mm"):
        if not isinstance(body[name], list) or len(body[name]) != 2:
            raise ValueError("invalid annulus coordinates")
        for x in body[name]:
            number(x)
    outer = number(body["radius_mm"])
    inner = number(body["bore_radius_mm"])
    lo, hi = body["z_mm"]
    volume = body["volume_mm3"]
    if (
        not EPS < inner < outer
        or hi - lo <= EPS
        or type(volume) not in (float, int)
        or not math.isclose(
            volume,
            math.pi * (outer**2 - inner**2) * (hi - lo),
            abs_tol=1e-8,
            rel_tol=1e-8,
        )
    ):
        raise ValueError("inconsistent annulus volume")


def geometry(cam, roller):
    """Closed-form full-turn extrema. The follower is on the upper tangent branch."""
    for body in (cam, roller):
        _validate(body)
    x, y = cam["bore_mm"]
    cx, cy = cam["center_mm"]
    gx, gy = roller["center_mm"]
    e = math.hypot(cx - x, cy - y)
    h = gx - x
    distance = cam["radius_mm"] + roller["radius_mm"]
    errors = []
    if math.dist(roller["center_mm"], roller["bore_mm"]) > EPS:
        errors.append("eccentric_roller")
    if e <= EPS:
        errors.append("no_eccentricity")
    if gy <= cy or abs(math.hypot(gx - cx, gy - cy) - distance) > EPS:
        errors.append("initial_tangency")
    if e + abs(h) >= distance - EPS:
        errors.append("guide_out_of_reach")
    if errors:
        return {"failures": errors}
    low, high = [y + math.sqrt((distance + s * e) ** 2 - h * h) for s in (-1, 1)]
    overlap = min(cam["z_mm"][1], roller["z_mm"][1]) - max(
        cam["z_mm"][0], roller["z_mm"][0]
    )
    return {
        "failures": [],
        "eccentricity_mm": e,
        "offset_mm": h,
        "roller_center_y_mm": [low, high],
        "stroke_mm": high - low,
        "max_pressure_deg": math.degrees(math.asin((abs(h) + e) / distance)),
        "overlap_mm": max(0, overlap),
        "web_mm": [
            b["radius_mm"]
            - b["bore_radius_mm"]
            - math.dist(b["center_mm"], b["bore_mm"])
            for b in (cam, roller)
        ],
    }


def poses(cam, roller, metrics):
    """Include actual extrema even when none coincide with the regular samples."""
    x, y = cam["bore_mm"]
    cx, cy = cam["center_mm"]
    gx, gy = roller["center_mm"]
    phase = math.atan2(cy - y, cx - x)
    e = metrics["eccentricity_mm"]
    distance = cam["radius_mm"] + roller["radius_mm"]
    angles = [math.tau * i / SAMPLES for i in range(SAMPLES)]
    angles.extend((a - phase) % math.tau for a in (0, math.pi))
    low, high = metrics["roller_center_y_mm"]
    angles.extend(
        (
            (math.atan2(low - y, gx - x) + math.pi - phase) % math.tau,
            (math.atan2(high - y, gx - x) - phase) % math.tau,
        )
    )
    for angle in sorted(set(angles)):
        u = x + e * math.cos(phase + angle)
        v = y + e * math.sin(phase + angle)
        lift = v + math.sqrt(distance**2 - (gx - u) ** 2)
        yield {
            "angle_rad": angle,
            "dy_mm": lift - gy if angle else 0.0,
            "normal": [(gx - u) / distance, (lift - v) / distance],
        }


def assess(cam, roller, rule):
    contract(rule)
    metrics = geometry(cam, roller)
    errors = metrics["failures"]
    if not errors:
        low, high = metrics["roller_center_y_mm"]
        if low < rule["guide_y_mm"][0] - EPS or high > rule["guide_y_mm"][1] + EPS:
            errors.append("guide_travel")
        if (
            not rule["stroke_mm"][0] - EPS
            <= metrics["stroke_mm"]
            <= rule["stroke_mm"][1] + EPS
        ):
            errors.append("stroke")
        if metrics["max_pressure_deg"] > rule["max_pressure_deg"] + EPS:
            errors.append("pressure_angle")
        if metrics["overlap_mm"] < rule["minimum_overlap_mm"] - EPS:
            errors.append("axial_overlap")
        if min(metrics["web_mm"]) < rule["minimum_web_mm"] - EPS:
            errors.append("web")
    return metrics


def _witness(cam, roller, pose, measurement, release):
    """Locate the two measured points on the intended outer generators."""
    low = max(b["z_mm"][0] for b in (cam, roller))
    high = min(b["z_mm"][1] for b in (cam, roller))
    x, y = roller["center_mm"]
    nx, ny = pose["normal"]
    for point, delta in zip(measurement["nearest_mm"], (0, release), strict=True):
        radial = delta - roller["radius_mm"]
        target = [x + nx * radial, y + pose["dy_mm"] + ny * radial]
        if (
            not low - EPS <= point[2] <= high + EPS
            or math.dist(point[:2], target) > EPS
        ):
            raise ValueError("unexpected contact location")


def _supports(cam, roller, pose, contact):
    gap = contact["contact_gap"]
    if set(gap) != {"distance_mm", "nearest_mm"} or fit.validate_distance(gap) > EPS:
        raise ValueError("missing contact at common support")
    _witness(cam, roller, pose, gap, 0)
    nx, ny = pose["normal"]
    x, y = roller["center_mm"]
    target = [
        x - nx * roller["radius_mm"],
        y + pose["dy_mm"] - ny * roller["radius_mm"],
    ]
    for slab, body, sign in zip(contact["slabs"], (cam, roller), (1, -1), strict=True):
        if (
            set(slab) != {"distance_mm", "nearest_mm"}
            or abs(fit.validate_distance(slab) - 1) > EPS
        ):
            raise ValueError("inconsistent tangent support")
        a, b = slab["nearest_mm"]
        if (
            math.dist(a[:2], target) > EPS
            or not body["z_mm"][0] - EPS <= a[2] <= body["z_mm"][1] + EPS
            or math.dist(b, [target[0] + sign * nx, target[1] + sign * ny, a[2]]) > EPS
        ):
            raise ValueError("misplaced tangent support")


def verify(data, hashes, rule):
    if (
        not isinstance(data, dict)
        or set(data) != {"step_sha256", "bodies", "samples"}
        or data["step_sha256"] != hashes
        or not isinstance(data["bodies"], list)
        or len(data["bodies"]) != 2
        or not isinstance(data["samples"], list)
    ):
        raise ValueError("unbound contact evidence")
    contract(rule)
    cam, roller = data["bodies"]
    if cam is None or roller is None:
        if data["samples"]:
            raise ValueError("unsupported profile with samples")
        return {"status": "unverified", "failures": ["unsupported_profile"]}
    result = assess(cam, roller, rule)
    if result["failures"]:
        if data["samples"]:
            raise ValueError("unexpected contact evidence")
        return {"status": "rejected", **result}
    samples = data["samples"]
    for pose, row in zip(poses(cam, roller, result), samples, strict=True):
        if (
            not isinstance(row, dict)
            or set(row) != {"pose", "contact", "release"}
            or key(row["pose"]) != key(pose)
        ):
            raise ValueError("wrong contact pose")
        contact = row["contact"]
        if set(contact) == {"contact_gap", "slabs"}:
            _supports(cam, roller, pose, contact)
        elif (
            fit.verdict(contact, 0) != "contact_or_unresolved"
            or contact["overlap_mm3"] != 0
        ):
            raise ValueError("unconfirmed tangency")
        else:
            _witness(cam, roller, pose, contact, 0)
        if (
            fit.verdict(row["release"], 0) != "clear"
            or abs(row["release"]["distance_mm"] - RELEASE) > EPS
        ):
            raise ValueError("inconsistent release")
        _witness(cam, roller, pose, row["release"], RELEASE)
    return {"status": "verified_contact", "poses": len(samples), **result}


def check(first, second, rule):
    contract(rule)
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for name, raw in (("a", first), ("b", second)):
            if not isinstance(raw, bytes) or not 0 < len(raw) <= attachment.LIMIT:
                raise ValueError("bad contact STEP")
            (folder / f"{name}.step").write_bytes(raw)
        subprocess.run(
            kernel(folder, "cad.cam_worker", attachment.encode(rule).decode()),
            env=ENV,
            timeout=90,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        data = loads(critic._artifact(folder, "contact.json", 131072))
    verdict = verify(data, [attachment.digest(first), attachment.digest(second)], rule)
    return {
        "schema": "data-gen/cam/1",
        "contract": rule,
        "manufacturing_qualified": False,
        **verdict,
        **data,
    }


def run(root, first, second, rule, *, replay=False):
    if replay:
        recipes.private(root)
    elif root.exists() or root.is_symlink():
        raise ValueError("expected a new contact directory")
    result = check(edits._step(first), edits._step(second), rule)
    encoded = attachment.encode(result)
    if replay:
        if critic._artifact(root, "audit.json") != encoded:
            raise ValueError("changed contact evidence")
    else:
        with TemporaryDirectory(dir=root.parent) as tmp:
            folder = Path(tmp)
            (folder / "audit.json").write_bytes(encoded)
            folder.rename(root)
    return {
        "audit_id": key(result),
        "replayed": replay,
        **{k: v for k, v in result.items() if k not in ("bodies", "samples")},
    }
