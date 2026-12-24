"""Bounded straight translation. Reconstruct interval coverage outside the CAD worker."""

import json
import math
import subprocess
from collections import deque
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


def trace(start, minimum, probe):
    """A translated solid's separation can fall by at most the travel distance.

    For a gap d at one endpoint, d - minimum - guard mm of travel is safe
    from that end. Accept an interval only when the two safe spans cover it.
    """
    length = math.hypot(*start)
    gaps = {}
    intervals = deque([(0.0, 1.0)])
    lower = math.inf

    def sample(t):
        result = probe(t)
        if t in (0, 1) or "overlap_mm3" in result:
            status = fit.verdict(result, minimum)
            if status != "clear":
                return {
                    "status": status,
                    "fraction": t,
                    "offset_mm": offset_at(start, t),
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
    length = math.hypot(*start)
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


def check(first, second, moving, plan, minimum, endpoint):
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
    report = verify(samples, plan["start_mm"], minimum)
    if len(samples) > 1:
        final = samples[1]["measurement"]
        if fit.verdict(final, minimum) != endpoint["status"] or any(
            endpoint[k] != v for k, v in final.items()
        ):
            raise ValueError("insertion endpoint differs from static fit")
    return report, samples
