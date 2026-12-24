"""Planar offset slider-crank: measured pivots, exact travel and bounded sweeps."""

import math
import subprocess
from itertools import combinations, product
from pathlib import Path
from tempfile import TemporaryDirectory

from ..isolation import ENV, kernel
from ..program import number
from ..strict import key, loads
from . import attachment, critic, edits, insertion, recipes

PARTS = ("crank", "rod", "slider", "fixture")
PAIRS = tuple(combinations(range(4), 2))
EPS = 1e-6


def contract(rule):
    if not isinstance(rule, dict) or set(rule) != {
        "stroke_mm",
        "guide_x_mm",
        "guide_y_mm",
        "max_rod_deg",
        "minimum_mm",
        "pin_radius_mm",
        "radial_gap_mm",
        "return_ratio",
    }:
        raise ValueError("invalid linkage limits")
    for name in ("stroke_mm", "guide_x_mm", "radial_gap_mm", "return_ratio"):
        span = rule[name]
        if (
            not isinstance(span, list)
            or len(span) != 2
            or not number(span[0]) < number(span[1])
        ):
            raise ValueError("invalid linkage interval")
    if (
        rule["stroke_mm"][0] <= EPS
        or rule["return_ratio"][0] < 1
        or rule["radial_gap_mm"][0] <= EPS
        or not 0 < number(rule["max_rod_deg"]) < 90
        or number(rule["minimum_mm"]) <= EPS
        or number(rule["pin_radius_mm"]) <= EPS
    ):
        raise ValueError("invalid linkage requirement")
    number(rule["guide_y_mm"])
    return rule


def kinematics(radius, length, h):
    """Right-hand branch. A zero horizontal rod projection is singular."""
    if radius <= EPS or length <= radius + abs(h) + EPS:
        return {"failures": ["no_full_turn"]}
    low, high = [math.sqrt((length + s * radius) ** 2 - h * h) for s in (-1, 1)]
    # CCW input. The outer and inner dead centers are not generally 180 degrees apart.
    outer = math.atan2(h, high)
    inner = math.pi + math.atan2(h, low)
    retract = inner - outer
    extend = math.tau - retract
    return {
        "radius_mm": radius,
        "length_mm": length,
        "offset_mm": h,
        "travel_mm": [low, high],
        "stroke_mm": high - low,
        "extend_deg": math.degrees(extend),
        "retract_deg": math.degrees(retract),
        "return_ratio": max(extend, retract) / min(extend, retract),
        "rod_deg": math.degrees(math.asin((radius + abs(h)) / length)),
        "failures": [],
    }


def pose(metrics, t):
    angle = math.tau * t
    r, L, h = (metrics[k] for k in ("radius_mm", "length_mm", "offset_mm"))
    x, y = r * math.cos(angle), r * math.sin(angle)
    dy = h - y
    dx = math.sqrt(L * L - dy * dy)
    return [[0.0, 0.0, angle], [x, y, math.atan2(dy, dx)], [x + dx, h, 0.0]]


def _dimensions(part, count):
    if not isinstance(part, dict) or set(part) != {"bounds_mm", "bores"}:
        raise ValueError("bad linkage evidence")
    bounds = part["bounds_mm"]
    if (
        not isinstance(bounds, list)
        or len(bounds) != 6
        or any(type(v) not in (int, float) or not math.isfinite(v) for v in bounds)
        or any(a >= b for a, b in zip(bounds[:3], bounds[3:], strict=True))
    ):
        raise ValueError("invalid link bounds")
    holes = part["bores"]
    if not isinstance(holes, list) or len(holes) != count:
        return False
    for i, hole in enumerate(holes):
        if not isinstance(hole, list) or len(hole) != 3:
            raise ValueError("bad pivot measurement")
        x, y, r = map(number, hole)
        if (
            abs(y) > EPS
            or (i == 0 and abs(x) > EPS)
            or (i == 1 and x <= EPS)
            or r <= EPS
        ):
            return False
        if any(
            pos - r < bounds[j] - EPS or pos + r > bounds[j + 3] + EPS
            for j, pos in enumerate((x, y))
        ):
            raise ValueError("pivot outside link")
    return True


def assess(parts, rule):
    contract(rule)
    if not isinstance(parts, list) or len(parts) != 4:
        raise ValueError("expected four linkage members")
    if not all(_dimensions(p, n) for p, n in zip(parts, (2, 2, 1, 0), strict=True)):
        return {"status": "unverified", "failures": ["unsupported_pivots"]}
    r, L = [part["bores"][1][0] for part in parts[:2]]
    h = rule["guide_y_mm"]
    metrics = kinematics(r, L, h)
    failures = metrics["failures"]
    if failures:
        return {"status": "rejected", **metrics}
    check_limits(metrics, rule)
    gaps = [hole[2] - rule["pin_radius_mm"] for part in parts for hole in part["bores"]]
    if (
        not rule["radial_gap_mm"][0] - EPS
        <= min(gaps)
        <= max(gaps)
        <= rule["radial_gap_mm"][1] + EPS
    ):
        failures.append("pin_clearance")
    return {
        "status": "rejected" if failures else "ready",
        "pin_gaps_mm": gaps,
        **metrics,
    }


def check_limits(metrics, rule):
    failures = metrics["failures"]
    low, high = metrics["travel_mm"]
    if low < rule["guide_x_mm"][0] - EPS or high > rule["guide_x_mm"][1] + EPS:
        failures.append("guide_travel")
    if (
        not rule["stroke_mm"][0] - EPS
        <= metrics["stroke_mm"]
        <= rule["stroke_mm"][1] + EPS
    ):
        failures.append("stroke")
    if metrics["rod_deg"] > rule["max_rod_deg"] + EPS:
        failures.append("rod_angle")
    if (
        not rule["return_ratio"][0] - EPS
        <= metrics["return_ratio"]
        <= rule["return_ratio"][1] + EPS
    ):
        failures.append("return_ratio")


def paths(parts, metrics, minimum, *, tight=False):
    """Bound every point's speed per radian, then add relative speeds per pair."""
    r, L, h = (metrics[k] for k in ("radius_mm", "length_mm", "offset_mm"))
    q = abs(h) + r
    projection = math.sqrt(L * L - q * q)
    boxes = [p["bounds_mm"] for p in parts]

    def reach(box):
        return (
            max(math.hypot(*p) for p in product(*zip(box[:2], box[3:5], strict=True)))
            + insertion.GUARD_MM
        )

    # |d(phi)/d(theta)| <= r/projection. The slider is the rod tip.
    speeds = [
        reach(boxes[0]),
        r + reach(boxes[1]) * r / projection,
        r + L * r / projection,
        0.0,
    ]
    if tight:
        # Slider derivative = r*(-sin(theta) + cos(theta)*dy/dx).
        # By Cauchy-Schwarz its magnitude is <= r*L/projection. A point
        # on the pivot segment interpolates endpoint velocities. Only the
        # residual distance to that segment needs the angular speed term.
        x0, y0, _, x1, y1, _ = boxes[1]
        residual = (
            math.hypot(max(0, -x0, x1 - L), max(abs(y0), abs(y1))) + insertion.GUARD_MM
        )
        speeds[2] = r * L / projection
        speeds[1] = min(speeds[1], speeds[2] + residual * r / projection)
    for i, j in PAIRS:
        gap = (
            max(boxes[i][2] - boxes[j][5], boxes[j][2] - boxes[i][5])
            - insertion.GUARD_MM
        )
        bound = math.tau * (speeds[i] + speeds[j])
        if not math.isfinite(bound) or bound <= 0:
            raise ValueError("invalid motion envelope")
        yield (i, j), gap if gap >= minimum else None, {"travel_bound_mm": bound}


def verify(data, request):
    if (
        not isinstance(data, dict)
        or set(data) != {"request_id", "parts", "samples"}
        or data["request_id"] != key(request)
        or not isinstance(data["samples"], list)
    ):
        raise ValueError("unbound linkage evidence")
    rule = request["contract"]
    metrics = assess(data["parts"], rule)
    if metrics["status"] != "ready":
        if data["samples"]:
            raise ValueError("unexpected linkage evidence")
        return metrics
    reports = []
    minimum = rule["minimum_mm"]
    for (pair, gap, bound), samples in zip(
        paths(data["parts"], metrics, minimum, tight=request.get("tight", False)),
        data["samples"],
        strict=True,
    ):
        if gap is not None:
            if samples != []:
                raise ValueError("unexpected layer samples")
            row = {
                "status": "clear",
                "method": "z_separation",
                "lower_bound_mm": gap,
                "poses": 0,
            }
        else:
            row = insertion.verify(samples, bound, minimum)
            row.update(method="coupled_sweep", **bound)
            if "fraction" in row:
                row["pose"] = pose(metrics, row["fraction"])
        reports.append({**row, "parts": [PARTS[i] for i in pair]})
    states = {r["status"] for r in reports}
    status = (
        "clear"
        if states == {"clear"}
        else "unverified"
        if states - {"clear", "interference", "insufficient_clearance"}
        else "rejected"
    )
    return {**metrics, "status": status, "paths": reports}


def check(blobs, rule, *, tight=False):
    contract(rule)
    if type(tight) is not bool:
        raise ValueError("invalid motion bound selection")
    if len(blobs) != 4 or any(
        not isinstance(b, bytes) or not 0 < len(b) <= attachment.LIMIT for b in blobs
    ):
        raise ValueError("invalid linkage STEP inputs")
    request = {"step_sha256": [attachment.digest(b) for b in blobs], "contract": rule}
    if tight:
        request["tight"] = True
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for part, blob in zip(PARTS, blobs, strict=True):
            (folder / f"{part}.step").write_bytes(blob)
        subprocess.run(
            kernel(folder, "cad.crank_worker", attachment.encode(request).decode()),
            timeout=110,
            env=ENV,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        evidence = loads(critic._artifact(folder, "paths.json", 2000000))
    return {
        "schema": "data-gen/crank/1",
        **request,
        **verify(evidence, request),
        "evidence": evidence,
        "manufacturing_qualified": False,
    }


def run(root, files, rule, *, replay=False, tight=False):
    if replay:
        recipes.private(root)
    elif root.exists() or root.is_symlink():
        raise ValueError("expected new crank audit directory")
    audit = check([edits._step(f) for f in files], rule, tight=tight)
    raw = attachment.encode(audit)
    if replay:
        if critic._artifact(root, "audit.json") != raw:
            raise ValueError("changed crank audit")
    else:
        with TemporaryDirectory(dir=root.parent) as tmp:
            folder = Path(tmp)
            (folder / "audit.json").write_bytes(raw)
            folder.rename(root)
    return {
        "audit_id": key(audit),
        "replayed": replay,
        **{k: v for k, v in audit.items() if k != "evidence"},
    }
