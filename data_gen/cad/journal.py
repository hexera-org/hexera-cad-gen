"""Installed shaft/bore engagement using STEP wall evidence, not feature names."""

import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from ..isolation import ENV, kernel
from ..program import identifier, number
from ..strict import key, loads
from . import attachment, fit

EPS = 1e-6
ERRORS = (
    "shaft_radius_error_mm",
    "bore_radius_error_mm",
    "relative_offset_mm",
    "axial_float_mm",
)


def contract(parts, items):
    if items is None:
        return []
    if not isinstance(items, list) or not 1 <= len(items) <= 6:
        raise ValueError("expected one to six journal contracts")
    pairs = set()
    for item in items:
        if not isinstance(item, dict) or set(item) != {
            "shaft",
            "bearing",
            "axis",
            "station_mm",
            "radial_gap_mm",
            "minimum_engagement_mm",
            "datum_tolerance_mm",
            *ERRORS,
        }:
            raise ValueError("invalid journal fields")
        pair = frozenset(identifier(item[k]) for k in ("shaft", "bearing"))
        station = item["station_mm"]
        gap = item["radial_gap_mm"]
        if (
            len(pair) != 2
            or not pair.issubset(parts)
            or pair in pairs
            or item["axis"] not in ("x", "y", "z")
            or not isinstance(station, list)
            or len(station) != 3
            or not isinstance(gap, list)
            or len(gap) != 2
            or not EPS < number(gap[0]) < number(gap[1])
            or number(item["minimum_engagement_mm"]) <= EPS
            or any(number(item[k]) < 0 for k in (*ERRORS, "datum_tolerance_mm"))
        ):
            raise ValueError("invalid journal contract")
        for value in station:
            number(value)
        pairs.add(pair)
    return items


def _distance(a, b, i):
    return math.hypot(*(a[j] - b[j] for j in range(3) if j != i))


def validate_walls(walls):
    if not isinstance(walls, list) or len(walls) > 128:
        raise ValueError("invalid wall count")
    for wall in walls:
        if (
            not isinstance(wall, dict)
            or set(wall) != {"axis", "inward", "radius_mm", "rims_mm", "area_mm2"}
            or wall["axis"] not in ("x", "y", "z")
            or type(wall["inward"]) is not bool
            or not isinstance(wall["rims_mm"], list)
            or len(wall["rims_mm"]) != 2
            or not all(map(fit._point, wall["rims_mm"]))
        ):
            raise ValueError("invalid journal evidence")
        a, b = wall["rims_mm"]
        i = "xyz".index(wall["axis"])
        radius = number(wall["radius_mm"])
        area = wall["area_mm2"]
        length = b[i] - a[i]
        if (
            radius <= EPS
            or length <= EPS
            or _distance(a, b, i) > EPS
            or type(area) not in (int, float)
            or not math.isfinite(area)
            or not math.isclose(
                area, math.tau * radius * length, abs_tol=1e-8, rel_tol=1e-8
            )
        ):
            raise ValueError("inconsistent cylindrical wall")


def _select(walls, item, inward):
    validate_walls(walls)
    found = []
    for wall in walls:
        a, b = wall["rims_mm"]
        i = "xyz".index(wall["axis"])
        station = item["station_mm"]
        if (
            wall["axis"] == item["axis"]
            and wall["inward"] == inward
            and a[i] + EPS < station[i] < b[i] - EPS
            and max(_distance(r, station, i) for r in (a, b))
            <= item["datum_tolerance_mm"] + EPS
        ):
            found.append(wall)
    return found


def assess(item, shaft, bearing):
    """Bound the local radial gap and the minimum overlap for either sign of float."""
    shafts = _select(shaft, item, False)
    bores = _select(bearing, item, True)
    if len(shafts) != 1 or len(bores) != 1:
        return {"status": "unverified", "matches": [len(shafts), len(bores)]}
    land, bore = shafts[0], bores[0]
    i = "xyz".index(item["axis"])
    a, b = land["rims_mm"]
    c, d = bore["rims_mm"]
    float_mm = item["axial_float_mm"]
    # Overlap is the positive part of the minimum of four affine spans.
    overlap = min(
        max(0, min(b[i] + s, d[i]) - max(a[i] + s, c[i])) for s in (-float_mm, float_mm)
    )
    offset = max(_distance(x, y, i) for x in (a, b) for y in (c, d))
    gap = bore["radius_mm"] - land["radius_mm"]
    error = (
        offset
        + item["relative_offset_mm"]
        + item["shaft_radius_error_mm"]
        + item["bore_radius_error_mm"]
    )
    low, high = item["radial_gap_mm"]
    failures = []
    if (
        land["radius_mm"] <= item["shaft_radius_error_mm"]
        or bore["radius_mm"] <= item["bore_radius_error_mm"]
    ):
        failures.append("invalid_radius_range")
    if gap - error < low - EPS:
        failures.append("tight")
    if gap + error > high + EPS:
        failures.append("loose")
    if overlap < item["minimum_engagement_mm"] - EPS:
        failures.append("short")
    return {
        "status": "rejected" if failures else "pass",
        "failures": failures,
        "shaft": land,
        "bore": bore,
        "axis_offset_mm": offset,
        "nominal_gap_mm": gap,
        "gap_range_mm": [gap - error, gap + error],
        "minimum_overlap_mm": overlap,
    }


def check(first, second, parts, item):
    hashes = [attachment.digest(data) for data in (first, second)]
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, data in (("a", first), ("b", second)):
            if not 0 < len(data) <= attachment.LIMIT:
                raise ValueError("invalid journal input")
            (root / f"{name}.step").write_bytes(data)
        subprocess.run(
            kernel(root, "cad.journal_worker"),
            check=True,
            timeout=30,
            env=ENV,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        path = root / "walls.json"
        if (
            path.is_symlink()
            or not path.is_file()
            or not 0 < path.stat().st_size <= 131072
        ):
            raise ValueError("missing journal evidence")
        data = loads(path.read_bytes())
    if (
        set(data) != {"step_sha256", "walls"}
        or data["step_sha256"] != hashes
        or not isinstance(data["walls"], list)
        or len(data["walls"]) != 2
    ):
        raise ValueError("unbound journal evidence")
    indexed = dict(zip(parts, data["walls"], strict=True))
    return {
        **assess(item, indexed[item["shaft"]], indexed[item["bearing"]]),
        "walls_id": key(data),
        "contract_id": key(item),
    }
