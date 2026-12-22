"""Advisory straight-entry witnesses from the imported boundary, not cut history."""

import math
from itertools import combinations

import gmsh
import numpy as np

from .. import privacy
from . import bores, finishing, milling

EPS = bores.EPS
TOOL = milling.FIELDS - {"id", "from", "tip_mm"}


def contract(query):
    if not isinstance(query, dict) or set(query) != {"tools"}:
        raise ValueError("expected a tool list")
    tools = query["tools"]
    if not isinstance(tools, list) or not 1 <= len(tools) <= 4:
        raise ValueError("expected 1..4 tools")
    for tool in tools:
        if not isinstance(tool, dict) or tool.keys() != TOOL:
            raise ValueError("invalid discovery tool")
        milling.tooling(tool)
    return tools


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


def _floor(face, bounds):
    """One rectangular wire, four perpendicular walls facing the floor center."""
    model = gmsh.model
    normal = model.getNormal(face[1], [0, 0])
    axis = int(np.argmax(abs(normal)))
    if np.linalg.norm(np.delete(normal, axis)) > 1e-9:
        return None
    center = list(model.occ.getCenterOfMass(*face))
    if not bounds[axis] + EPS < center[axis] < bounds[axis + 3] - EPS:
        return None
    loops = model.occ.getCurveLoops(face[1])[1]
    if len(loops) != 1 or len(loops[0]) != 4:
        return None
    distances = {}
    for tag in loops[0]:
        edge = (1, int(tag))
        other = set(model.getAdjacencies(*edge)[0]) - {face[1]}
        if len(other) != 1 or model.getType(*edge) != "Line":
            return None
        wall = int(next(iter(other)))
        if model.getType(2, wall) != "Plane":
            return None
        n = model.getNormal(wall, [0, 0])
        j = int(np.argmax(abs(n)))
        if j == axis or np.linalg.norm(np.delete(n, j)) > 1e-9:
            return None
        offset = center[j] - model.occ.getCenterOfMass(*edge)[j]
        if offset * n[j] <= EPS:
            return None
        distances[j, n[j] > 0] = abs(offset)
    if len(distances) != 4 or not math.isclose(
        model.occ.getMass(*face),
        4 * math.sqrt(math.prod(distances.values())),
        rel_tol=1e-8,
        abs_tol=1e-8,
    ):
        return None
    side = "xyz"[axis] + ("max" if normal[axis] > 0 else "min")
    return {
        "rectangular": True,
        "radius_limit_mm": min(distances.values()),
        "tips": {side: center},
    }


def features(bounds):
    found = []
    skipped = 0
    for face in gmsh.model.getEntities(2):
        kind = gmsh.model.getType(*face)
        if kind == "Cylinder":
            data = bores.cylinder(face)
            if not data["inward"]:
                continue
            feature = _bore(face, data, bounds)
            if feature is None:
                skipped += 1
        elif kind == "Plane":
            feature = _floor(face, bounds)
        else:
            continue
        if feature:
            found.append(feature)
    found.sort(key=lambda f: (sorted(f["tips"].items()), f["radius_limit_mm"]))
    return found, skipped


def _trial(facts, feature, side, tool, bounds, steps):
    point = feature["tips"][side]
    axis = "xyz".index(side[0])
    depth = abs(bounds[axis + 3 * (side[1:] == "max")] - point[axis])
    row = {
        "depth_mm": depth,
        "stickout_to_keep_holder_outside_mm": depth + tool["holder_clearance_mm"],
    }
    try:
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


def inspect(tools, facts, bounds, steps):
    if facts["shells"] != 1:
        return {"status": "fail", "sealed_cavities": facts["shells"] - 1}
    found, skipped = features(bounds)
    result = {"total": len(found), "unsupported_cylinders": skipped}
    count = sum(len(f["tips"]) for f in found) * len(tools)
    if not count or count > 24:
        return {**result, "status": "unverified", "requested_routes": count}
    for feature in found:
        feature["trials"] = [
            {
                side: _trial(facts, feature, side, tool, bounds, steps)
                for side in feature["tips"]
            }
            for tool in tools
        ]
    return {**result, "features": found}


def _subsets(items):
    for count in range(1, len(items) + 1):
        yield from combinations(items, count)


def _relief(features, tools, bounds, program):
    """Prepare an untrusted repair trial, never mutate a revision here."""
    if len(features) != 1 or len(program) >= 64 or program[-1]["op"] in finishing.OPS:
        return {}
    feature = features[0]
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
            used = {s["id"] for s in program}
            name = next(f"relief_{j}" for j in range(65) if f"relief_{j}" not in used)
            return {
                "repair_trial": {
                    "billet_milling": {"access": [witness]},
                    "patches": [[{"id": name, "op": "cut", "shape": shape}]],
                }
            }
    return {}


def feedback(report, tools, bounds, program):
    """Minimize distinct sides, then tool count, then prefer supplied tool order."""
    row = privacy.observations(report) if report else {"status": "unverified"}
    if "features" not in row:
        return (
            row
            if row.get("status") in ("fail", "unverified")
            else {"status": "unverified"}
        )
    if not row["features"] or row["total"] != len(row["features"]):
        return {"status": "unverified"}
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
    for j, (i, side) in enumerate(selected):
        feature = row["features"][j]
        feature.update(tool_index=i, side=side)
        access.append(
            {
                **tools[i],
                "id": f"target_{j}",
                "tip_mm": feature["tips"][side],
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
