"""Full-depth projected stock accounting for one unobstructed pocket."""

import math
from itertools import combinations

import gmsh
import numpy as np

from .. import arcs


def _components(loops):
    groups = [[loop] for loop in loops if arcs.area(loop) > 0]
    for loop in loops:
        if arcs.area(loop) < 0:
            (parent,) = [group for group in groups if arcs.inside(loop[0].a, group[0])]
            parent.append(loop)
    if not groups or sum(map(len, groups)) != len(loops):
        raise ValueError("invalid sweep topology")
    return groups


def partition(contours, footprints, depth, *, locate=False):
    """Fragment a fresh stock prism and the sweeps together. Bit i means tool i.

    Never sum tool areas: even disconnected center regions may have overlapping
    footprints. The zero mask is stock not reached by any of the supplied tools.
    """
    model = gmsh.model
    original = model.getCurrent()
    model.add("pocket_stock")
    try:
        occ = model.occ
        bodies = []
        owners = []
        for index, loops in [(-1, contours), *footprints.items()]:
            for group in _components(loops):
                bodies.extend(
                    arcs.extrude_contours(group, np.zeros(3), np.eye(3), depth)
                )
                owners.append(index)
        if owners.count(-1) != 1 or len(bodies) > 97:
            raise ValueError("invalid stock or stage complexity")
        # Independently cut every multi-tool subset out of a fresh copy.
        # Marginals cannot distinguish complementary and nested cuts.
        checks = []
        for count in range(2, len(footprints) + 1):
            for indices in combinations(footprints, count):
                tools = [p for p, i in zip(bodies, owners, strict=True) if i in indices]
                residual, _ = occ.cut(occ.copy(bodies[:1]), occ.copy(tools))
                remaining = math.fsum(_mass(p) for p in residual)
                checks.append(
                    {"mask": sum(1 << i for i in indices), "residual_mm3": remaining}
                )
        pieces, mapping = occ.fragment(bodies[:1], bodies[1:])
        if (
            not 1 <= len(pieces) <= 1024
            or set(pieces) != set(mapping[0])
            or len(set(pieces)) != len(pieces)
        ):
            raise ValueError("sweep escaped projected stock")
        masks = dict.fromkeys(pieces, 0)
        for index, parts in zip(owners, mapping, strict=True):
            if not parts:
                raise ValueError("lost tool sweep")
            if index >= 0:
                for part in parts:
                    if masks[part] & (1 << index):
                        raise ValueError("overlapping components")
                    masks[part] |= 1 << index
        volumes = {}
        for part, mask in masks.items():
            volumes.setdefault(mask, []).append(_mass(part))
        cells = [
            {"mask": m, "volume_mm3": math.fsum(volumes[m])} for m in sorted(volumes)
        ]
        result = {"stock_cells": cells, "stock_checks": checks}
        if locate:
            result["fragments"] = [
                [_mass(part), *occ.getCenterOfMass(*part), *occ.getBoundingBox(*part)]
                for part, mask in masks.items()
                if mask == 0
            ]
        return result
    finally:
        model.remove()
        model.setCurrent(original)


def _mass(part):
    v = gmsh.model.occ.getMass(*part)
    if part[0] != 3 or not 0 < v < math.inf:
        raise ValueError("invalid stock fragment")
    return v


def _close(actual, expected):
    if not math.isclose(actual, expected, rel_tol=1e-8, abs_tol=1e-7):
        raise ValueError("inconsistent stage volume")


def _validate(row, coverage, tools, depth, total):
    volumes = {}
    allowed = sum(1 << i for i in coverage)
    for cell in row["stock_cells"]:
        mask, v = cell["mask"], cell["volume_mm3"]
        if (
            type(mask) is not int
            or mask < 0
            or mask & ~allowed
            or mask in volumes
            or type(v) not in (int, float)
            or not 0 < v < math.inf
        ):
            raise ValueError("invalid tool membership")
        volumes[mask] = v
    _close(math.fsum(volumes.values()), total)
    required = {
        mask
        for mask in range(1, 1 << len(tools))
        if mask.bit_count() > 1 and not mask & ~allowed
    }
    for check in row["stock_checks"]:
        mask, value = check["mask"], check["residual_mm3"]
        if (
            type(mask) is not int
            or mask not in required
            or type(value) not in (int, float)
            or not 0 <= value < math.inf
        ):
            raise ValueError("invalid residual evidence")
        required.remove(mask)
        remaining = math.fsum(v for m, v in volumes.items() if not m & mask)
        _close(remaining, value)
        if bool(remaining) != bool(value):
            raise ValueError("uncertain full coverage")
    if required:
        raise ValueError("missing subset check")
    for i, c in coverage.items():
        cut = math.fsum(v for m, v in volumes.items() if m & (1 << i))
        left = math.fsum(v for m, v in volumes.items() if not m & (1 << i))
        _close(cut, c["reachable_mm2"] * depth)
        _close(left, c["unreachable_mm2"] * depth)
        if not cut or (left == 0) != c["boundary_matched"]:
            raise ValueError("lost stock or sweep")
        # Every larger fully clear rolling disk is covered by the smaller
        # fully clear disk. A partition claiming extra area violates nesting.
        for j, other in coverage.items():
            if (
                not other["holder_limited"]
                and tools[j]["cutter_radius_mm"] <= tools[i]["cutter_radius_mm"]
                and any(m & (1 << i) and not m & (1 << j) for m in volumes)
            ):
                raise ValueError("non-nested cutter footprints")
    return volumes


def _sequence(indices, volumes, total, depth, coverage):
    stages = []
    mask = 0
    for i in indices:
        bit = 1 << i
        new = math.fsum(v for m, v in volumes.items() if m & bit and not m & mask)
        mask |= bit
        left = math.fsum(v for m, v in volumes.items() if not m & mask)
        fraction = 1 - left / total
        if not 0 < fraction <= 1 or (
            fraction == 1
            and (
                left
                or not any(
                    coverage[j]["boundary_matched"] for j in indices if (1 << j) & mask
                )
            )
        ):
            raise ValueError("unresolved combined boundary")
        stages.append(
            {
                "tool_index": i,
                "new_mm3": new,
                "residual_mm3": left,
                "residual_mm2": left / depth,
                "fraction": fraction,
            }
        )
    return stages


def plan(row, query, bounds, checked):
    """Recompute every score from disjoint volumes and checked entry evidence."""
    tools = query["tools"]
    (feature,) = row["features"]
    (side,) = feature["tips"]
    axis = "xyz".index(side[0])
    depth = abs(bounds[axis + 3 * side.endswith("max")] - feature["tips"][side][axis])
    total = feature["floor_area_mm2"] * depth
    coverage = {}
    unknown = False
    budget = len(tools)
    for i, (trial, tool) in enumerate(zip(feature["trials"], tools, strict=True)):
        route = trial[side]
        if route["status"] != "pass":
            unknown |= route["status"] != "fail"
            continue
        if not checked(
            route, feature, {"minimum_floor_fraction": 0}, tool, side, bounds
        ):
            raise ValueError("unverified tool stage")
        c = route["coverage"]
        budget += c["entries_checked"]
        coverage[i] = c
    if (
        not coverage
        or type(row["routes_budgeted"]) is not int
        or not budget <= row["routes_budgeted"] <= 24
    ):
        raise ValueError("missing stage evidence")
    volumes = _validate(row, coverage, tools, depth, total)
    usable = [
        i
        for i, c in coverage.items()
        if not query.get("single_entry") or c["center_components"] == 1
    ]
    result = {
        "projected_stock_mm3": total,
        "stages": _sequence(usable, volumes, total, depth, coverage),
    }
    for count in range(1, len(usable) + 1):
        for indices in combinations(usable, count):
            stages = _sequence(indices, volumes, total, depth, coverage)
            final = stages[-1]
            if final["fraction"] < query["minimum_floor_fraction"] or final[
                "residual_mm3"
            ] > query.get("maximum_residual_mm3", math.inf):
                continue
            targets = []
            for i in indices:
                for point in coverage[i]["entries_mm"]:
                    targets.append(
                        {
                            **tools[i],
                            "id": f"target_{len(targets)}",
                            "tip_mm": point,
                            "from": [side],
                        }
                    )
            return {
                **result,
                "status": "pass",
                "plan": stages,
                "suggested": {"access": targets, "max_directions": 1},
            }
    unknown |= any(c["holder_limited"] for c in coverage.values())
    return {**result, "status": "unverified" if unknown else "fail"}
