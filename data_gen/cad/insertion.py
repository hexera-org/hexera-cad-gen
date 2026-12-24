"""Bounded translation or fixed-axis sweep. Verify interval coverage on the host."""

import json
import math
import subprocess
from collections import deque
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from ..isolation import ENV, kernel
from ..program import number
from ..strict import key, loads
from . import attachment, fit

LIMIT = 513
GUARD_MM = 1e-5


def contract(parts, insertion):
    if insertion is None:
        return None
    name, offset = insertion
    if (
        name not in parts
        or not isinstance(offset, list)
        or len(offset) != 3
        or math.hypot(*map(number, offset)) <= GUARD_MM
    ):
        raise ValueError("invalid moving part or starting offset")
    return {
        "part": name,
        "start_mm": list(map(float, offset)),
        "guard_mm": GUARD_MM,
        "pose_limit": LIMIT,
    }


def offset_at(start, fraction):
    return [(1 - fraction) * v for v in start]


def rotation_contract(parts, rotation):
    name, pivot, axis, angle = rotation
    if (
        name not in parts
        or not isinstance(pivot, list)
        or len(pivot) != 3
        or not isinstance(axis, list)
        or len(axis) != 3
        or not 1e-6 <= abs(number(angle)) <= 360
    ):
        raise ValueError("invalid rotation part, axis, pivot or angle")
    length = math.hypot(*map(number, axis))
    if length < 1e-6:
        raise ValueError("degenerate rotation axis")
    return {
        "part": name,
        "pivot_mm": [float(number(x)) for x in pivot],
        "axis": [x / length for x in axis],
        "start_deg": float(angle),
        "guard_mm": GUARD_MM,
        "pose_limit": LIMIT,
    }


def rotation_pose(plan, fraction):
    return {
        "pivot_mm": plan["pivot_mm"],
        "axis": plan["axis"],
        "angle_deg": plan["start_deg"] * (1 - fraction),
    }


def _cross(a, b):
    return [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]


def rotate_point(point, pose):
    pivot, axis = pose["pivot_mm"], pose["axis"]
    theta = math.radians(pose["angle_deg"])
    v = [x - y for x, y in zip(point, pivot, strict=True)]
    first = _cross(axis, v)
    second = _cross(axis, first)
    return [
        x + math.sin(theta) * a + (1 - math.cos(theta)) * b
        for x, a, b in zip(point, first, second, strict=True)
    ]


def sweep_bound(plan, bounds):
    """Axis distance is convex: the largest box-corner distance bounds all points."""
    if (
        not isinstance(bounds, list)
        or len(bounds) != 6
        or not all(type(x) in (int, float) and math.isfinite(x) for x in bounds)
        or any(a >= b for a, b in zip(bounds[:3], bounds[3:], strict=True))
    ):
        raise ValueError("invalid swept solid bounds")
    axis = plan["axis"]
    if not math.isclose(math.hypot(*axis), 1, abs_tol=1e-12, rel_tol=0):
        raise ValueError("expected normalized axis")
    radius = (
        max(
            math.hypot(
                *_cross(
                    axis, [x - y for x, y in zip(corner, plan["pivot_mm"], strict=True)]
                )
            )
            for corner in product(*zip(bounds[:3], bounds[3:], strict=True))
        )
        + GUARD_MM
    )
    if not math.isfinite(radius):
        raise ValueError("invalid sweep radius")
    return {**plan, "radius_bound_mm": radius}


def _length(start):
    if isinstance(start, dict):
        if set(start) == {"travel_bound_mm"}:
            length = start["travel_bound_mm"]
            if type(length) not in (int, float):
                raise ValueError("invalid travel bound")
        else:
            length = abs(math.radians(start["start_deg"])) * start["radius_bound_mm"]
        if not math.isfinite(length) or length <= 0:
            raise ValueError("invalid travel bound")
        return length
    return math.hypot(*start)


def trace(start, minimum, probe):
    """Separation can fall by at most the maximum point travel.

    For a gap d at one endpoint, d - minimum - guard mm of travel is safe
    from that end. Accept an interval only when the two safe spans cover it.
    """
    length = _length(start)
    gaps = {}
    intervals = deque([(0.0, 1.0)])
    lower = math.inf

    def sample(t):
        result = probe(t)
        if t in (0, 1) or "overlap_mm3" in result:
            status = fit.verdict(result, minimum)
            if status != "clear":
                pose = {}
                if not isinstance(start, dict):
                    pose["offset_mm"] = offset_at(start, t)
                elif "start_deg" in start:
                    pose["rotation"] = rotation_pose(start, t)
                return {
                    "status": status,
                    "fraction": t,
                    **pose,
                    "measurement": result,
                }
        elif set(result) != {"distance_mm", "nearest_mm"}:
            raise ValueError("invalid insertion sample")
        gap = fit.validate_distance(result)
        if gap <= 1e-6 or gap < minimum:
            raise ValueError("missing fit check for suspect pose")
        gaps[t] = gap

    for t in (0.0, 1.0):
        failure = sample(t)
        if failure:
            return failure
    while intervals:
        a, b = intervals.popleft()
        travel = length * (b - a)
        if abs(gaps[a] - gaps[b]) > travel + 2 * GUARD_MM:
            raise ValueError("inconsistent distance along path")
        bound = min(gaps[a], gaps[b], (gaps[a] + gaps[b] - travel) / 2) - GUARD_MM
        if bound >= minimum and bound > 1e-6:
            lower = min(lower, bound)
            continue
        mid = (a + b) / 2
        if (
            len(gaps) >= LIMIT
            or mid in (a, b)
            or min(gaps[a], gaps[b]) <= minimum + GUARD_MM
        ):
            return {"status": "unverified", "unresolved_interval": [a, b]}
        failure = sample(mid)
        if failure:
            return failure
        intervals.extend(((a, mid), (mid, b)))
    return {"status": "clear", "lower_bound_mm": lower}


def verify(samples, start, minimum):
    if not isinstance(samples, list) or not 1 <= len(samples) <= LIMIT:
        raise ValueError("missing or excessive path evidence")
    stream = deque(samples)

    def probe(t):
        sample = stream.popleft() if stream else None
        if (
            not isinstance(sample, dict)
            or set(sample) != {"fraction", "measurement"}
            or type(sample["fraction"]) is not float
            or sample["fraction"] != t
        ):
            raise ValueError("incomplete or out-of-order path evidence")
        return sample["measurement"]

    report = trace(start, minimum, probe)
    if stream:
        raise ValueError("unexpected path evidence")
    if report["status"] == "clear":
        _check_coverage(samples, start, minimum)
    return {**report, "poses": len(samples), "samples_id": key(samples)}


def _check_coverage(samples, start, minimum):
    """Independently cover the whole path without assuming a subdivision order."""
    length = _length(start)
    spans = []
    for sample in samples:
        center = length * sample["fraction"]
        radius = sample["measurement"]["distance_mm"] - GUARD_MM - max(minimum, 1e-6)
        if radius > 0:
            spans.append((center - radius, center + radius))
    end = 0.0
    for left, right in sorted(spans):
        if left > end:
            break
        end = max(end, right)
    if end < length:
        raise ValueError("uncovered insertion interval")


def check(first, second, moving, plan, minimum, endpoint, *, bounds=None):
    if type(moving) is not int or moving not in (0, 1) or number(minimum) < 0:
        raise ValueError("invalid moving index or clearance")
    rotating = "start_deg" in plan
    if rotating:
        plan = sweep_bound(plan, bounds)
    hashes = [attachment.digest(data) for data in (first, second)]
    request = {
        "step_sha256": hashes,
        "moving": moving,
        "plan": plan,
        "minimum_mm": minimum,
    }
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, data in (("a", first), ("b", second)):
            (root / f"{name}.step").write_bytes(data)
        subprocess.run(
            kernel(root, "cad.insertion_worker", json.dumps(request, allow_nan=False)),
            check=True,
            env=ENV,
            timeout=60,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        path = root / "path.json"
        if (
            path.is_symlink()
            or not path.is_file()
            or not 0 < path.stat().st_size <= 524288
        ):
            raise ValueError("missing path evidence")
        result = loads(path.read_bytes())
    if (
        set(result) != {"request_id", "samples"}
        or result["request_id"] != key(request)
        or hashes != endpoint["step_sha256"]
        or minimum != endpoint["minimum_mm"]
    ):
        raise ValueError("unbound insertion inputs")
    samples = result["samples"]
    report = verify(samples, plan if rotating else plan["start_mm"], minimum)
    if rotating:
        report["radius_bound_mm"] = plan["radius_bound_mm"]
    if len(samples) > 1:
        final = samples[1]["measurement"]
        if fit.verdict(final, minimum) != endpoint["status"] or any(
            endpoint[k] != v for k, v in final.items()
        ):
            raise ValueError("insertion endpoint differs from static fit")
    return report, samples
