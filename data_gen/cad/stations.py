"""Section metrology on arbitrary planes of the imported part, not its source."""

import math

import gmsh
import numpy as np

from ..program import number
from .language import gauges


def contract(items, values):
    resolved = gauges(items, values)
    if not 1 <= len(resolved) <= 8 or len({item["id"] for item in resolved}) != len(
        resolved
    ):
        raise ValueError("expected 1..8 distinct stations")
    result = []
    for item in resolved:
        shape = item["shape"]
        if shape and shape[0] == "minimum_area":
            if (
                set(item) != {"id", "shape"}
                or len(shape) != 8
                or math.hypot(*shape[4:7]) < 1e-8
                or shape[7] <= 0
            ):
                raise ValueError("invalid minimum section")
            direction = np.array(shape[4:7], float)
            result.append(
                {
                    "center_mm": shape[1:4],
                    "normal": (direction / np.linalg.norm(direction)).tolist(),
                    "minimum_area_mm2": shape[7],
                }
            )
            continue
        if (
            item.keys() != {"id", "shape", "area_tolerance_mm2", "center_tolerance_mm"}
            or len(shape) != 10
            or shape[0] != "station"
        ):
            raise ValueError("invalid station")
        center = shape[1:4]
        normal = np.array(shape[4:7], float)
        area, components, holes = shape[7:]
        at = number(item["area_tolerance_mm2"])
        ct = number(item["center_tolerance_mm"])
        if (
            math.hypot(*normal) < 1e-8
            or not 0 <= at < area
            or ct < 0
            or type(components) is not int
            or not 1 <= components <= 32
            or type(holes) is not int
            or not 0 <= holes <= 64
        ):
            raise ValueError("invalid section target")
        result.append(
            {
                "center_mm": center,
                "normal": (normal / math.hypot(*normal)).tolist(),
                "area_mm2": area,
                "components": components,
                "holes": holes,
                "area_tolerance_mm2": at,
                "center_tolerance_mm": ct,
            }
        )
    return result


def _section(body, target, bounds):
    m = gmsh.model
    occ = m.occ
    center = target["center_mm"]
    # Strictly enclose the artifact even if its envelope check failed.
    low, high = np.array(bounds).reshape(2, 3)
    radius = 1 + math.hypot(*np.maximum(abs(low - center), abs(high - center)))
    plane = occ.addDisk(*center, radius, radius, zAxis=target["normal"])
    parts, _ = occ.intersect([(2, plane)], occ.copy([body]))
    try:
        if len(parts) > 32 or any(d != 2 for d, _ in parts):
            raise ValueError("unsupported section result")
        if not parts:
            return {"components": 0}
        areas = [occ.getMass(*f) for f in parts]
        if not all(math.isfinite(v) and v > 0 for v in areas):
            raise ValueError("invalid section area")
        total = math.fsum(areas)
        centers = np.array([occ.getCenterOfMass(*f) for f in parts])
        loops = [len(occ.getCurveLoops(tag)[0]) for _, tag in parts]
        if not all(loops) or not np.isfinite(centers).all():
            raise ValueError("invalid section topology")
        return {
            "components": len(parts),
            "holes": sum(loops) - len(parts),
            "area_mm2": total,
            "center_mm": (np.array(areas) @ centers / total).tolist(),
        }
    finally:
        if parts:
            occ.remove(parts, recursive=True)


def _matches(target, row):
    if "minimum_area_mm2" in target:
        area = row.get("area_mm2")
        return (
            type(row["components"]) is int
            and 1 <= row["components"] <= 32
            and type(area) in (int, float)
            and math.isfinite(area)
            and area >= target["minimum_area_mm2"]
            and len(row["center_mm"]) == 3
            and all(math.isfinite(v) for v in row["center_mm"])
            and abs(
                np.subtract(row["center_mm"], target["center_mm"]) @ target["normal"]
            )
            <= 1e-6
        )
    if type(row["components"]) is not int or row["components"] != target["components"]:
        return False
    point = row["center_mm"]
    area = row["area_mm2"]
    return (
        type(row["holes"]) is int
        and row["holes"] == target["holes"]
        and type(area) in (int, float)
        and area > 0
        and abs(area - target["area_mm2"]) <= target["area_tolerance_mm2"] + 1e-7
        and isinstance(point, list)
        and len(point) == 3
        and all(type(x) in (int, float) and math.isfinite(x) for x in point)
        and math.dist(point, target["center_mm"])
        <= target["center_tolerance_mm"] + 1e-6
        and abs(np.subtract(point, target["center_mm"]) @ target["normal"]) <= 1e-6
    )


def validate(targets, report):
    rows = report["measurements"]
    if (
        not isinstance(rows, list)
        or len(rows) != len(targets)
        or report["status"] != "pass"
        or not all(_matches(t, r) for t, r in zip(targets, rows, strict=True))
    ):
        raise ValueError("unconfirmed STEP stations")


def inspect(targets, bounds):
    (body,) = gmsh.model.getEntities(3)
    rows = [_section(body, t, bounds) for t in targets]
    ok = all(_matches(t, r) for t, r in zip(targets, rows, strict=True))
    return {"status": "pass" if ok else "fail", "measurements": rows}
