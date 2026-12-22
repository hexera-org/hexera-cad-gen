"""Advisory straight-entry witnesses from the imported boundary, not cut history."""

import math
from itertools import combinations

import gmsh

from .. import privacy
from ..program import number
from . import bores, cavities, finishing, milling, pockets, reach, stages, stepped

EPS = bores.EPS
TOOL = milling.FIELDS - {"id", "from", "tip_mm"}


def contract(query):
    if not isinstance(query, dict) or set(query) - {
        "minimum_floor_fraction",
        "single_entry",
        "staged",
        "stepped",
        "cavity_tree",
        "roughing_radius_mm",
        "residual_map",
        "maximum_remnant_mm3",
        "maximum_residual_mm3",
    } != {"tools"}:
        raise ValueError("expected a tool list")
    if (
        "minimum_floor_fraction" in query
        and not 0 < number(query["minimum_floor_fraction"]) <= 1
    ):
        raise ValueError("invalid floor fraction")
    if "single_entry" in query and (
        type(query["single_entry"]) is not bool or "minimum_floor_fraction" not in query
    ):
        raise ValueError("single_entry requires a floor coverage query")
    if "staged" in query and (
        type(query["staged"]) is not bool or "minimum_floor_fraction" not in query
    ):
        raise ValueError("staged requires a floor coverage query")
    if "stepped" in query and (
        type(query["stepped"]) is not bool or not query.get("staged")
    ):
        raise ValueError("stepped requires staged coverage")
    if "cavity_tree" in query and (
        type(query["cavity_tree"]) is not bool
        or not query.get("staged")
        or query.get("stepped")
    ):
        raise ValueError("cavity_tree needs staged coverage without stepped")
    if "residual_map" in query and (
        type(query["residual_map"]) is not bool or not query.get("cavity_tree")
    ):
        raise ValueError("residual_map requires a cavity tree")
    if "maximum_remnant_mm3" in query and (
        not query.get("residual_map")
        or type(query["maximum_remnant_mm3"]) not in (int, float)
        or not 0 <= query["maximum_remnant_mm3"] <= 1e12
    ):
        raise ValueError("invalid individual remnant limit or missing residual_map")
    if "roughing_radius_mm" in query and (
        not query.get("cavity_tree")
        or type(query["roughing_radius_mm"]) not in (int, float)
        or not 0.001 <= query["roughing_radius_mm"] <= 10000
    ):
        raise ValueError("roughing radius requires a cavity tree and a positive radius")
    if "maximum_residual_mm3" in query:
        limit = query["maximum_residual_mm3"]
        if (
            not query.get("staged")
            or type(limit) not in (int, float)
            or not 0 <= limit <= 1e12
        ):
            raise ValueError("invalid staged residual limit")
    tools = query["tools"]
    if not isinstance(tools, list) or not 1 <= len(tools) <= 4:
        raise ValueError("expected 1..4 tools")
    for tool in tools:
        if not isinstance(tool, dict) or tool.keys() != TOOL:
            raise ValueError("invalid discovery tool")
        milling.tooling(tool)
    return query


def _shoulder(cap, point, outer):
    """A coaxial annulus can lead into a smaller bore, unlike a blind disk."""
    model = gmsh.model
    loops = model.occ.getCurveLoops(cap[1])[1]
    if len(loops) != 2 or any(len(loop) != 1 for loop in loops):
        return False
    radii = []
    for loop in loops:
        edge = (1, int(loop[0]))
        if (
            model.getType(*edge) != "Circle"
            or math.dist(model.occ.getCenterOfMass(*edge), point) > EPS
        ):
            return False
        radii.append(model.occ.getMass(*edge) / math.tau)
    inner, rim = sorted(radii)
    return (
        abs(outer - rim) <= EPS
        and inner < outer - EPS
        and math.isclose(
            model.occ.getMass(*cap),
            math.pi * (outer**2 - inner**2),
            rel_tol=1e-8,
            abs_tol=1e-8,
        )
    )


def _bore(face, data, bounds):
    wall = bores.axial_wall(face, data)
    if wall is None:
        return None
    axis, ends = wall
    model = gmsh.model
    radius = data["diameter_mm"] / 2
    depth = ends[1][0][axis] - ends[0][0][axis]
    if depth < 0.001 or not math.isclose(
        model.occ.getMass(*face), math.tau * radius * depth, rel_tol=1e-8, abs_tol=1e-8
    ):
        return None
    openings = []
    shoulder = False
    for high, (rim, cap) in enumerate(ends):
        normal = model.getNormal(cap[1], [0, 0])[axis]
        if abs(normal) < 1 - 1e-9:
            return None
        if (normal > 0) == bool(high):
            openings.append(high)
        elif len(model.getBoundary([cap], combined=False)) != 1 or not math.isclose(
            model.occ.getMass(*cap), math.pi * radius**2, rel_tol=1e-8, abs_tol=1e-8
        ):
            if not _shoulder(cap, rim, radius):
                return None
            shoulder = True
    if not openings:
        return None
    tips = {}
    for high in openings:
        point = ends[1 - high][0].copy()
        # Through holes require reaching the opposite rim, not the midpoint.
        # An envelope rim is a model datum; keep interior floor measurements raw.
        end = bounds[axis + 3 * (1 - high)]
        if len(openings) == 2 and abs(point[axis] - end) <= EPS:
            point[axis] = end
        tips["xyz"[axis] + ("max" if high else "min")] = point
    return {
        "cylindrical": True,
        "annular_shoulder": shoulder,
        "through": len(tips) == 2,
        "radius_limit_mm": radius,
        "tips": tips,
    }


def features(bounds, steps):
    found = []
    skipped = set()
    walls = set()
    for face in gmsh.model.getEntities(2):
        kind = gmsh.model.getType(*face)
        contours = None
        if kind == "Cylinder":
            data = bores.cylinder(face)
            if not data["inward"]:
                continue
            feature = _bore(face, data, bounds)
            if feature is None:
                skipped.add(face[1])
        elif kind == "Plane":
            floor = pockets.floor(face, bounds, steps)
            if not floor:
                continue
            feature, curved, contours = floor
            walls.update(curved)
        else:
            continue
        if feature:
            found.append((feature, contours))
    found.sort(
        key=lambda item: (sorted(item[0]["tips"].items()), item[0]["radius_limit_mm"])
    )
    return found, len(skipped - walls)


def _trial(facts, feature, side, tool, bounds, steps):
    point = feature["tips"][side]
    axis = "xyz".index(side[0])
    depth = abs(bounds[axis + 3 * (side[1:] == "max")] - point[axis])
    row = {
        "depth_mm": depth,
        "stickout_to_keep_holder_outside_mm": depth + tool["holder_clearance_mm"],
    }
    try:
        radius = tool["cutter_radius_mm"]
        if feature["radius_limit_mm"] < radius <= feature.get("radius_upper_mm", 0):
            return {**row, "status": "unverified", "unresolved_fit": True}
        target = {**tool, "id": "test", "tip_mm": point, "from": [side]}
        policy = milling.contract({"access": [target]}, {}, bounds)
        report = milling.inspect(policy, facts, bounds, steps)
        route = report["targets"]["test"]["routes"][side]
        if route["status"] == "pass":
            milling.validate_pass(policy, facts, bounds, report)
            if tool["cutter_radius_mm"] > feature["radius_limit_mm"]:
                return {**row, "status": "unverified"}
        if any(s["status"] == "unverified" for s in route["segments"].values()):
            return {**row, "status": "unverified"}
        return {
            **row,
            "status": route["status"],
            **{
                k + "_collision_mm3": s["violation_mm3"]
                for k, s in route["segments"].items()
                if s["status"] == "fail"
            },
        }
    except (ValueError, ArithmeticError, KeyError, TypeError):
        return {**row, "status": "unverified"}


def _coverage(trial, contours, tool, query, feature, side, *, collect=None):
    if trial["status"] != "pass":
        return
    trial["centerline_clear"] = True
    radius = tool["cutter_radius_mm"]
    holder = trial["depth_mm"] > tool["stickout_mm"] - tool["holder_clearance_mm"]
    clearance = (
        tool["holder_radius_mm"] + tool["holder_clearance_mm"] if holder else radius
    )
    try:
        result = reach.measure(contours, radius, clearance, collect=collect)
    except (ValueError, ArithmeticError):
        trial.update(status="unverified", coverage_unresolved=True)
        return
    i = "xyz".index(side[0])
    sign = 1 if side.endswith("max") else -1

    def world(uv):
        u, v = uv
        point = feature["tips"][side].copy()
        point[(i + 1) % 3] = u
        point[(i + 2) % 3] = sign * v
        return point

    result["entries_mm"] = [world(uv) for uv in result.pop("entries_uv")]
    if "missed_uv" in result:
        result["missed_point_mm"] = world(result.pop("missed_uv"))
    # A holder kept inside the entire floor projection is sufficient, but
    # may be unnecessarily restrictive at a stepped opening.
    trial["coverage"] = result
    result["holder_limited"] = holder
    result["clearance_radius_mm"] = clearance
    # In staged mode an individual pass qualifies a sweep, not the union.
    # Check every entry even if this tool alone would miss the target.
    if query.get("staged"):
        return
    if result["fraction"] < query["minimum_floor_fraction"]:
        trial["insufficient_coverage"] = True
    if query.get("single_entry") and result["center_components"] != 1:
        trial["multiple_entries"] = True
    if trial.get("insufficient_coverage") or trial.get("multiple_entries"):
        trial["status"] = "unverified" if holder else "fail"


def _verify_entries(route, tool, side, facts, bounds, steps, remaining):
    if route["status"] != "pass" or "coverage" not in route:
        return remaining
    points = route["coverage"]["entries_mm"]
    if not points or len(points) > remaining:
        route.update(status="unverified", entry_budget_exceeded=True)
        return remaining
    targets = [
        {**tool, "id": f"entry_{i}", "tip_mm": point, "from": [side]}
        for i, point in enumerate(points)
    ]
    try:
        policy = milling.contract({"access": targets}, {}, bounds)
        report = milling.inspect(policy, facts, bounds, steps)
        milling.validate_pass(policy, facts, bounds, report)
        route["coverage"]["entries_checked"] = len(points)
    except (ValueError, TypeError, KeyError, ArithmeticError):
        route.update(status="unverified", entry_check_failed=True)
    return remaining - len(points)


def inspect(query, facts, bounds, steps):
    tools = query["tools"]
    if facts["shells"] != 1:
        return {"status": "fail", "sealed_cavities": facts["shells"] - 1}
    if query.get("stepped"):
        return stepped.inspect(query, facts, bounds, steps)
    if query.get("cavity_tree"):
        return cavities.inspect(query, facts, bounds, steps)
    found, skipped = features(bounds, steps)
    result = {"total": len(found), "unsupported_cylinders": skipped}
    staged = query.get("staged", False)
    if staged and (skipped or len(found) != 1 or not found[0][1]):
        return {**result, "status": "unverified", "needs_single_floor": True}
    count = sum(len(f["tips"]) for f, _ in found) * len(tools)
    if not count or count > 24:
        return {**result, "status": "unverified", "requested_routes": count}
    remaining = 24 - count
    for feature, contours in found:
        feature["trials"] = [
            {
                side: _trial(facts, feature, side, tool, bounds, steps)
                for side in feature["tips"]
            }
            for tool in tools
        ]
        if (
            contours
            and "minimum_floor_fraction" in query
            and not feature["obstruction_mm3"]
        ):
            footprints = {}
            for i, (trial, tool) in enumerate(
                zip(feature["trials"], tools, strict=True)
            ):
                for side, route in trial.items():
                    swept = [] if staged else None
                    _coverage(
                        route, contours, tool, query, feature, side, collect=swept
                    )
                    remaining = _verify_entries(
                        route, tool, side, facts, bounds, steps, remaining
                    )
                    if staged and route["status"] == "pass":
                        footprints[i] = swept
            if footprints:
                (floor_side,) = feature["tips"]
                depth = feature["trials"][0][floor_side]["depth_mm"]
                result.update(stages.partition(contours, footprints, depth))
    if "minimum_floor_fraction" in query:
        result["floor_count"] = sum(contours is not None for _, contours in found)
        result["routes_budgeted"] = 24 - remaining
    return {**result, "features": [f for f, _ in found]}


def _subsets(items):
    for count in range(1, len(items) + 1):
        yield from combinations(items, count)


def _relief(features, tools, bounds, program):
    """Prepare an untrusted repair trial, never mutate a revision here."""
    if len(features) != 1 or len(program) >= 64 or program[-1]["op"] in finishing.OPS:
        return {}
    feature = features[0]
    used = {s["id"] for s in program}
    name = next(f"relief_{j}" for j in range(65) if f"relief_{j}" not in used)
    options = []
    for i, trial in enumerate(feature["trials"]):
        for side, result in sorted(trial.items()):
            if (
                result["status"] != "fail"
                or not result.get("holder_collision_mm3")
                or result.get("cutter_collision_mm3")
                or tools[i]["cutter_radius_mm"] > feature["radius_limit_mm"]
            ):
                continue
            witness = {
                **tools[i],
                "id": "target_0",
                "from": [side],
                "tip_mm": feature["tips"][side],
            }
            shape = milling.sweeps(witness, side, bounds)["holder"]
            options.append(
                {
                    "tool_index": i,
                    "side": side,
                    "estimated_removal_mm3": result["holder_collision_mm3"],
                    "trial": {
                        "billet_milling": {"access": [witness]},
                        "removal_windows": [shape],
                        "patches": [[{"id": name, "op": "cut", "shape": shape}]],
                    },
                }
            )
    if not options:
        return {}
    # The tips and tools differ between options. Do not silently substitute
    # one contract for another within the same measured repair search.
    options.sort(key=lambda o: (o["estimated_removal_mm3"], o["tool_index"], o["side"]))
    return {"repair_trial": options[0]["trial"], "relief_options": options}


def _checked_coverage(result, feature, query, tool, side, bounds):
    coverage = result.get("coverage", {})
    try:
        count = coverage["center_components"]
        area = feature["floor_area_mm2"]
        covered = coverage["reachable_mm2"]
        fraction = coverage["fraction"]
        axis = "xyz".index(side[0])
        height = feature["tips"][side][axis]
        depth = abs(bounds[axis + 3 * (side[1:] == "max")] - height)
        holder = depth > tool["stickout_mm"] - tool["holder_clearance_mm"]
        radius = tool["cutter_radius_mm"]
        clearance = (
            tool["holder_radius_mm"] + tool["holder_clearance_mm"] if holder else radius
        )
        entries = coverage["entries_mm"]
        return (
            type(count) is int
            and 1 <= count <= 24
            and result.get("centerline_clear") is True
            and result["depth_mm"] == depth
            and coverage["holder_limited"] is holder
            and type(coverage["entries_checked"]) is int
            and count == len(entries) == coverage["entries_checked"]
            and len(set(map(tuple, entries))) == count
            and all(
                len(p) == 3
                and p[axis] == height
                and all(
                    bounds[i] <= number(v) <= bounds[i + 3] for i, v in enumerate(p)
                )
                for p in entries
            )
            and (count == 1 or not query.get("single_entry"))
            and type(coverage["boundary_matched"]) is bool
            and (fraction != 1 or (coverage["boundary_matched"] and not holder))
            and 0 < coverage["center_area_mm2"] <= covered
            and 0 <= coverage["unreachable_mm2"]
            and math.isclose(
                covered + coverage["unreachable_mm2"], area, rel_tol=1e-9, abs_tol=1e-8
            )
            and math.isclose(covered / area, fraction, rel_tol=1e-9, abs_tol=1e-10)
            and query["minimum_floor_fraction"] <= fraction <= 1
            and coverage["clearance_radius_mm"] == clearance
        )
    except (KeyError, TypeError, ArithmeticError, ValueError, IndexError):
        return False


def feedback(report, tools, bounds, program, *, query=None, facts=None):
    """Minimize distinct sides, then tool count, then prefer supplied tool order."""
    row = privacy.observations(report) if report else {"status": "unverified"}
    if query and (query.get("stepped") or query.get("cavity_tree")):
        try:
            if query.get("cavity_tree"):
                return cavities.plan(row, query, bounds, facts)
            return stepped.plan(row, query, bounds, facts)
        except (ValueError, KeyError, TypeError, IndexError, ArithmeticError):
            return {"status": "unverified"}
    if "features" not in row:
        return (
            row
            if row.get("status") in ("fail", "unverified")
            else {"status": "unverified"}
        )
    if not row["features"] or row["total"] != len(row["features"]):
        return {"status": "unverified"}
    coverage = query is not None and "minimum_floor_fraction" in query
    if coverage and (
        not row.get("floor_count")
        or row["floor_count"] != sum("floor_area_mm2" in f for f in row["features"])
    ):
        return {**row, "status": "unverified"}
    choices = []
    for feature in row["features"]:
        if (
            len(feature["trials"]) != len(tools)
            or not feature["tips"]
            or not feature["tips"].keys() <= milling.SIDES
            or any(
                trial.keys() != feature["tips"].keys() for trial in feature["trials"]
            )
        ):
            return {"status": "unverified"}
        if (
            coverage
            and "floor_area_mm2" in feature
            and not feature.get("obstruction_mm3")
        ):
            if query.get("staged"):
                if row["total"] != 1 or row["unsupported_cylinders"]:
                    return {"status": "unverified"}
                try:
                    result = stages.plan(row, query, bounds, _checked_coverage)
                    if result["status"] == "pass":
                        milling.contract(result["suggested"], {}, bounds)
                    return {**row, **result}
                except (ValueError, TypeError, KeyError, IndexError, ArithmeticError):
                    return {"status": "unverified"}
            for tool, trial in zip(tools, feature["trials"], strict=True):
                for side, result in trial.items():
                    if result["status"] == "pass" and not _checked_coverage(
                        result, feature, query, tool, side, bounds
                    ):
                        return {"status": "unverified"}
        choices.append(
            [
                (i, side)
                for i, trial in enumerate(feature["trials"])
                for side, r in trial.items()
                if r["status"] == "pass"
            ]
        )
    if row["unsupported_cylinders"]:
        return {**row, "status": "unverified"}
    if any(f.get("obstruction_mm3", 0) > 0 for f in row["features"]):
        return {**row, "status": "fail", "occluded": True}
    if not all(choices):
        failed = any(
            all(r["status"] == "fail" for trial in f["trials"] for r in trial.values())
            for f in row["features"]
        )
        if failed:
            return {
                **row,
                "status": "fail",
                **_relief(row["features"], tools, bounds, program),
            }
        return {**row, "status": "unverified"}
    best = None
    for sides in _subsets(sorted({s for options in choices for _, s in options})):
        for indices in _subsets(range(len(tools))):
            selections = [
                next(((i, s) for i, s in options if i in indices and s in sides), None)
                for options in choices
            ]
            if all(selections):
                plan = (len(sides), len(indices), indices, sides, selections)
                if best is None or plan < best:
                    best = plan
    if best is None:
        return {"status": "unverified"}
    _, _, _, sides, selected = best
    access = []
    for feature, (i, side) in zip(row["features"], selected, strict=True):
        feature.update(tool_index=i, side=side)
        points = [feature["tips"][side]]
        if coverage and "floor_area_mm2" in feature:
            points = feature["trials"][i][side]["coverage"]["entries_mm"]
        for point in points:
            access.append(
                {
                    **tools[i],
                    "id": f"target_{len(access)}",
                    "tip_mm": point,
                    "from": [side],
                }
            )
    suggested = {"access": access, "max_directions": len(sides)}
    milling.contract(suggested, {}, bounds)
    return {
        **row,
        "status": "pass",
        "suggested": suggested,
    }
