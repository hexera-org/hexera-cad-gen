"""Necessary conditions for milling from solid stock, not a machining plan."""

import math
from itertools import combinations

import gmsh

from ..crosscheck import gauge_conflicts
from ..inspect import occupancy, verdict
from ..program import identifier, number
from ..strict import key
from .language import scalar

SIDES = {axis + side for axis in "xyz" for side in ("min", "max")}
FIELDS = {
    "id",
    "tip_mm",
    "from",
    "cutter_radius_mm",
    "stickout_mm",
    "holder_radius_mm",
    "holder_clearance_mm",
}


def contract(data, values, bounds):
    """Resolve tip positions only; tool and setup choices stay fixed across edits."""
    if not isinstance(data, dict) or data.keys() - {"access", "max_directions"}:
        raise ValueError("invalid billet milling screen")
    items = data.get("access", [])
    if not isinstance(items, list) or ("access" in data and not items):
        raise ValueError("expected access witnesses")
    limit = data.get("max_directions", 6)
    if (
        type(limit) is not int
        or not 1 <= limit <= 6
        or ("max_directions" in data and not items)
    ):
        raise ValueError("invalid approach direction limit")
    targets = []
    seen = set()
    routes = 0
    for item in items:
        if not isinstance(item, dict) or item.keys() != FIELDS:
            raise ValueError("invalid milling witness")
        name = identifier(item["id"])
        sides, tip = item["from"], item["tip_mm"]
        if sides == "auto":
            # Do not guess a direction from the author's operations. Test every
            # stock side on the imported solid, under the same route budget.
            sides = sorted(SIDES)
        if (
            name in seen
            or not isinstance(tip, list)
            or len(tip) != 3
            or not isinstance(sides, list)
            or not 1 <= len(sides) <= 6
            or any(not isinstance(s, str) or s not in SIDES for s in sides)
            or len(set(sides)) != len(sides)
        ):
            raise ValueError("expected unique targets and approach sides")
        seen.add(name)
        routes += len(sides)
        if routes > 24:
            raise ValueError("too many milling approaches")
        try:
            tip = [scalar(v, values, set()) for v in tip]
        except (ArithmeticError, SyntaxError):
            raise ValueError("invalid access expression") from None
        radius = number(item["cutter_radius_mm"])
        holder = number(item["holder_radius_mm"])
        pad = number(item["holder_clearance_mm"])
        reach = number(item["stickout_mm"]) - pad
        if (
            not 0.001 <= radius <= holder
            or pad < 0.001
            or holder + pad > 10000
            or reach < 0.001
            or any(
                not bounds[i] <= coord <= bounds[i + 3] for i, coord in enumerate(tip)
            )
        ):
            raise ValueError("invalid tool or tip outside envelope")
        target = {**item, "tip_mm": tip, "from": sides}
        for side in sides:
            _sweeps(target, side, bounds)
        targets.append(target)
    return {"access": targets, "max_directions": limit}


def _sweeps(target, side, bounds):
    """Union of translated flat tool and padded holder up to the stock plane."""
    axis = side[0]
    i = "xyz".index(axis)
    high = side.endswith("max")
    tip = target["tip_mm"]
    depth = abs(bounds[i + 3 * high] - tip[i])
    pad = target["holder_clearance_mm"]
    reach = target["stickout_mm"] - pad
    if not 0.001 <= depth <= 10000:
        raise ValueError("invalid access depth")

    # Split at the padded holder nose. Beyond it the wider holder sweep
    # contains the shank sweep, so the volumes are disjoint, not double-counted.
    def cylinder(start, end, radius):
        base = list(tip)
        base[i] += start if high else -end
        return [axis, *base, end - start, radius]

    sweeps = {"cutter": cylinder(0, min(reach, depth), target["cutter_radius_mm"])}
    if depth > reach:
        if depth - reach < 0.001:
            raise ValueError("holder sweep too short to resolve")
        sweeps["holder"] = cylinder(reach, depth, target["holder_radius_mm"] + pad)
    return sweeps


def _route(body, sweeps, bounds, steps):
    checks = {}
    regions = []
    for name, shape in sweeps.items():
        location = {}
        _, capacity, overlap = occupancy(
            body, shape, void_bounds=bounds, localization=location
        )
        regions.append({"id": name, "expect": "void", "shape": shape})
        checks["region:" + name] = {
            "status": "fail" if overlap else "pass",
            "fixture_mm3": capacity,
            "violation_mm3": overlap,
            **location,
        }
    # The independent constructive predicate can veto a false zero from OCC
    # (e.g. almost coincident tool/part radii). Never grant a pass by sampling.
    conflicts = gauge_conflicts(
        {"spec": {"regions": regions, "bounds": bounds}, "steps": steps, "values": {}},
        checks,
    )
    checks.update(conflicts)
    return {
        "status": verdict(checks),
        "segments": {name: checks["region:" + name] for name in sweeps},
    }


def cover(rows, allowed):
    """Smallest common set of entry directions; no fixture or ordering claims."""
    options = [
        {s for s, r in row["routes"].items() if r["status"] in allowed}
        for row in rows.values()
    ]
    if not all(options):
        return None
    for count in range(1, 7):
        for sides in combinations(sorted(SIDES), count):
            if all(not choices.isdisjoint(sides) for choices in options):
                return list(sides)
    raise ValueError("invalid approach sides")


def _directions(rows, limit):
    clear = cover(rows, {"pass"})
    possible = cover(rows, {"pass", "unverified"})
    if clear and len(clear) <= limit:
        status = "pass"
    elif not possible or len(possible) > limit:
        status = "fail"
    else:
        status = "unverified"
    return {
        "status": status,
        "max_directions": limit,
        "clear_sides": clear,
        "lower_bound": len(possible) if possible else None,
    }


def inspect(policy, facts, bounds, steps):
    (body,) = gmsh.model.getEntities(3)
    cavities = facts["shells"] - 1
    if cavities < 0:
        raise ValueError("missing outer shell")
    result = {
        "status": "fail" if cavities else "pass",
        "sealed_cavities": cavities,
        "targets": {},
    }
    if cavities:
        return result
    for target in policy["access"]:
        routes = {}
        for side in target["from"]:
            sweeps = _sweeps(target, side, bounds)
            routes[side] = _route(body, sweeps, bounds, steps)
        states = {r["status"] for r in routes.values()}
        status = (
            "pass"
            if "pass" in states
            else "fail"
            if states == {"fail"}
            else "unverified"
        )
        result["targets"][target["id"]] = {
            "status": status,
            "tip_mm": target["tip_mm"],
            "routes": routes,
        }
    if policy["access"]:
        result["directions"] = _directions(result["targets"], policy["max_directions"])
        result["status"] = result["directions"]["status"]
    return result


def validate_pass(policy, facts, bounds, report):
    """Bind coverage and require a complete collision-free approach per target."""
    targets = policy["access"]
    rows = report["targets"]
    if (
        report["status"] != "pass"
        or facts["shells"] != 1
        or type(report["sealed_cavities"]) is not int
        or report["sealed_cavities"] != 0
        or not isinstance(rows, dict)
        or rows.keys() != {t["id"] for t in targets}
    ):
        raise ValueError("incomplete stock evidence")
    for target in targets:
        row = rows[target["id"]]
        routes = row["routes"]
        if (
            row["status"] != "pass"
            or key(row["tip_mm"]) != key(target["tip_mm"])
            or not isinstance(routes, dict)
            or routes.keys() != set(target["from"])
        ):
            raise ValueError("missing tool approaches")
        clear = False
        for side, route in routes.items():
            segments = route["segments"]
            sweeps = _sweeps(target, side, bounds)
            if (
                not isinstance(segments, dict)
                or segments.keys() != sweeps.keys()
                or verdict(segments) != route["status"]
            ):
                raise ValueError("inconsistent tool sweep")
            for name, segment in segments.items():
                if segment["status"] == "unverified":
                    continue
                capacity = segment["fixture_mm3"]
                shape = sweeps[name]
                maximum = math.pi * shape[-1] ** 2 * shape[-2]
                overlap = segment["violation_mm3"]
                # Axis lies in the envelope; an inscribed quarter disk must
                # fit, and a fully interior footprint has known exact volume.
                transverse = [i for i, axis in enumerate("xyz") if axis != shape[0]]
                distances = [
                    (shape[i + 1] - bounds[i], bounds[i + 3] - shape[i + 1])
                    for i in transverse
                ]
                inner = min(shape[-1], *(max(pair) for pair in distances))
                minimum = (
                    maximum
                    if all(min(pair) >= shape[-1] for pair in distances)
                    else math.pi * inner**2 * shape[-2] / 4
                )
                if (
                    type(capacity) not in (int, float)
                    or not minimum * (1 - 1e-6) <= capacity <= maximum * (1 + 1e-6)
                    or type(overlap) not in (int, float)
                    or not 0 <= overlap <= capacity * (1 + 1e-6)
                    or segment["status"] != ("fail" if overlap else "pass")
                ):
                    raise ValueError("invalid clearance evidence")
            clear |= route["status"] == "pass"
        if not clear:
            raise ValueError("no clear approach")
    if targets:
        directions = _directions(rows, policy["max_directions"])
        if directions["status"] != "pass" or key(directions) != key(
            report["directions"]
        ):
            raise ValueError("inconsistent joint approach plan")
