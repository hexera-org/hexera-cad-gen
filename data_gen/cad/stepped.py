"""One rectangular pocket stack, measured from STEP; one top-down pass per level."""

import math
from itertools import pairwise, product

import gmsh
import numpy as np

from .. import arcs, sketch
from ..inspect import occupancy
from ..program import number
from ..strict import key
from . import milling, reach, stages

EPS = 1e-6


def _frame(side):
    axis = "xyz".index(side[0])
    return axis, 1 if side.endswith("max") else -1, [(axis + 1) % 3, (axis + 2) % 3]


def _rect(wire, axes):
    model = gmsh.model
    if len(wire) != 4:
        raise ValueError("expected four walls")
    points = []
    for tag in wire:
        edge = (1, abs(int(tag)))
        if model.getType(*edge) != "Line":
            raise ValueError("nonlinear trim")
        lo, hi = model.getParametrizationBounds(*edge)
        a, b = model.getValue(*edge, [lo[0], hi[0]]).reshape(2, 3)[:, axes]
        if sum(abs(a - b) > EPS) != 1:
            raise ValueError("nonaxial edge")
        points.extend((a, b))
    low, high = np.min(points, axis=0), np.max(points, axis=0)
    if any(
        sum(math.dist(c, p) < EPS for p in points) != 2
        for c in product(*zip(low, high, strict=True))
    ):
        raise ValueError("invalid rectangle")
    return [*low.tolist(), *high.tolist()]


def _area(rect):
    x, y, u, v = rect
    return (u - x) * (v - y)


def _recognize(bounds):
    model = gmsh.model
    groups = {}
    for face in model.getEntities(2):
        if model.getType(*face) != "Plane":
            raise ValueError("nonplanar stock")
        n = model.getNormal(face[1], [0, 0])
        axis = int(np.argmax(abs(n)))
        if np.linalg.norm(np.delete(n, axis)) > 1e-9:
            raise ValueError("tilted wall")
        side = "xyz"[axis] + ("max" if n[axis] > 0 else "min")
        _, sign, axes = _frame(side)
        at = model.occ.getCenterOfMass(*face)[axis]
        depth = sign * (bounds[axis + 3 * (sign > 0)] - at)
        wires = model.occ.getCurveLoops(face[1])[1]
        if not 1 <= len(wires) <= 2:
            raise ValueError("branched cavity")
        rects = sorted((_rect(w, axes) for w in wires), key=_area, reverse=True)
        area = model.occ.getMass(*face)
        stages._close(area, _area(rects[0]) - sum(map(_area, rects[1:])))
        groups.setdefault(side, []).append((depth, rects, area))
    # Only the entry face has an inner wire at an envelope plane.
    (side,) = [
        s
        for s, faces in groups.items()
        if any(abs(d) < EPS and len(r) == 2 for d, r, _ in faces)
    ]
    faces = sorted(groups[side])
    (_, (_, opening), _), *floors = faces
    levels = []
    for depth, rects, area in floors:
        if math.dist(opening, rects[0]) > EPS:
            raise ValueError("unmatched shoulder")
        levels.append({"depth_mm": depth, "rect_mm": opening, "floor_area_mm2": area})
        opening = rects[1] if len(rects) == 2 else None
    if opening is not None:
        raise ValueError("missing floor")
    return side, levels


def _layers(bounds, side, levels):
    if side not in milling.SIDES or not 2 <= len(levels) <= 4:
        raise ValueError("expected two to four levels")
    axis, sign, axes = _frame(side)
    start = bounds[axis + 3 * (sign > 0)]
    parent = [bounds[j + k] for k in (0, 3) for j in axes]
    prior = 0
    for i, level in enumerate(levels):
        depth = number(level["depth_mm"])
        rect = list(map(number, level["rect_mm"]))
        thickness = depth - prior
        if (
            len(rect) != 4
            or min(rect[2] - rect[0], rect[3] - rect[1], thickness) < 0.001
            or depth >= bounds[axis + 3] - bounds[axis] - EPS
            or any(
                not parent[j] + EPS < rect[j] < rect[j + 2] < parent[j + 2] - EPS
                for j in range(2)
            )
        ):
            raise ValueError("invalid nesting")
        child = levels[i + 1]["rect_mm"] if i + 1 < len(levels) else None
        stages._close(
            level["floor_area_mm2"], _area(rect) - (_area(child) if child else 0)
        )
        point = [0.0] * 3
        point[axis] = start - sign * depth
        size = [0.0] * 3
        size[axis] = thickness
        for k, j in enumerate(axes):
            point[j] = rect[k]
            size[j] = rect[k + 2] - rect[k]
        if sign < 0:
            point[axis] -= thickness
        yield ["box", *point, *size]
        parent, prior = rect, depth


def _entry(side, bounds, level, tool):
    axis, sign, axes = _frame(side)
    rect = level["rect_mm"]
    tip = [0.0] * 3
    tip[axis] = bounds[axis + 3 * (sign > 0)] - sign * level["depth_mm"]
    for k, j in enumerate(axes):
        tip[j] = (rect[k] + rect[k + 2]) / 2
    return {**tool, "id": "entry", "from": [side], "tip_mm": tip}


def _stock(rect, thickness, r):
    x, y, u, v = rect
    contour = [
        [
            arcs.Edge(a, b, 0)
            for a, b in sketch.segments(
                np.array([[x, y], [u, y], [u, v], [x, v]], float)
            )
        ]
    ]
    swept = []
    coverage = reach.measure(contour, r, r, collect=swept)
    coverage["holder_limited"] = False
    if coverage["center_components"] != 1:
        raise ValueError("unresolved rectangular footprint")
    partition = stages.partition(contour, {0: swept}, thickness)
    volumes = stages._validate(
        partition,
        {0: coverage},
        [{"cutter_radius_mm": r}],
        thickness,
        _area(rect) * thickness,
    )
    return {"removed_mm3": volumes[1], "residual_mm3": volumes[0]}


def inspect(query, facts, bounds, steps):
    side, levels = _recognize(bounds)
    boxes = list(_layers(bounds, side, levels))
    (body,) = gmsh.model.getEntities(3)
    stock = ["box", *bounds[:3], *(bounds[j + 3] - bounds[j] for j in range(3))]
    _, material, missing = occupancy(body, stock, boxes)
    stages._close(material, facts["volume_mm3"])
    if missing or facts["faces"] != 6 + 5 * len(levels):
        raise ValueError("not a single stepped pocket in rectangular stock")
    axis, _, axes = _frame(side)
    obstructions = []
    for level, box in zip(levels, boxes, strict=True):
        _, capacity, blocked = occupancy(body, box, void_bounds=bounds)
        stages._close(capacity, math.prod(box[4:]))
        if blocked:
            raise ValueError("obstructed pocket layer")
        obstructions.append(blocked)
        level["trials"] = []
        for tool in query["tools"]:
            radius = tool["cutter_radius_mm"]
            if min(box[4 + j] for j in axes) <= 2 * radius:
                level["trials"].append({"status": "unverified", "no_center_area": True})
                continue
            entry = _entry(side, bounds, level, tool)
            policy = milling.contract({"access": [entry]}, {}, bounds)
            check = milling.inspect(policy, facts, bounds, steps)
            trial = {"status": check["status"], "tip_mm": entry["tip_mm"], "tool": tool}
            if check["status"] == "pass":
                milling.validate_pass(policy, facts, bounds, check)
                trial["entry_check"] = check
                trial.update(_stock(level["rect_mm"], box[4 + axis], radius))
            level["trials"].append(trial)
    return {
        "side": side,
        "levels": levels,
        "faces": facts["faces"],
        "shells": facts["shells"],
        "material_mm3": material,
        "outside_change_mm3": missing,
        "layer_obstructions_mm3": obstructions,
    }


def _clearance(outer, r, inner, inset):
    """Minimum distance inside a cleared rounded rectangle over a center box.

    The cleared opening is an inset rectangle plus a disk. Its erosion is
    convex, so containment of all four center-box corners is sufficient.
    """

    def margin(x, y):
        a = max(outer[0] + r - x, x - outer[2] + r)
        b = max(outer[1] + r - y, y - outer[3] + r)
        return r - (math.hypot(max(0, a), max(0, b)) + min(max(a, b), 0))

    return min(
        margin(x, y)
        for x, y in product(
            (inner[0] + inset, inner[2] - inset), (inner[1] + inset, inner[3] - inset)
        )
    )


def _verify(row, query, bounds, facts):
    side, levels = row["side"], row["levels"]
    axis, _, axes = _frame(side)
    boxes = list(_layers(bounds, side, levels))
    if row["shells"] != 1 or row["faces"] != 6 + 5 * len(levels):
        raise ValueError("invalid stock topology")
    if facts is not None:
        if row["faces"] != facts["faces"] or row["shells"] != facts["shells"]:
            raise ValueError("unbound stock topology")
        stages._close(row["material_mm3"], facts["volume_mm3"])
    total = math.fsum(math.prod(b[4:]) for b in boxes)
    stages._close(
        row["material_mm3"] + total,
        math.prod(bounds[i + 3] - bounds[i] for i in range(3)),
    )
    obstructions = row["layer_obstructions_mm3"]
    if len(obstructions) != len(levels) or any(
        type(x) not in (int, float) or x != 0
        for x in [row["outside_change_mm3"], *obstructions]
    ):
        raise ValueError("unverified layer partition")
    for level, box in zip(levels, boxes, strict=True):
        for tool, trial in zip(query["tools"], level["trials"], strict=True):
            if trial["status"] not in ("pass", "fail", "unverified"):
                raise ValueError("unknown entry verdict")
            if trial["status"] != "pass":
                continue
            if key(trial["tool"]) != key(tool):
                raise ValueError("changed stage tooling")
            r = tool["cutter_radius_mm"]
            if min(box[4 + j] for j in axes) <= 2 * r or key(trial["tip_mm"]) != key(
                _entry(side, bounds, level, tool)["tip_mm"]
            ):
                raise ValueError("unbound entry")
            target = _entry(side, bounds, level, tool)
            policy = milling.contract({"access": [target]}, {}, bounds)
            milling.validate_pass(policy, row, bounds, trial["entry_check"])
            stages._close(trial["residual_mm3"], (4 - math.pi) * r * r * box[4 + axis])
            stages._close(
                trial["residual_mm3"] + trial["removed_mm3"], math.prod(box[4:])
            )
            if min(trial["removed_mm3"], trial["residual_mm3"]) <= 0:
                raise ValueError("invalid layer volumes")
    return total


def _sequence(levels, indices, query):
    tools = query["tools"]
    plan = []
    for i, index in enumerate(indices):
        level = levels[i]
        tool = tools[index]
        trial = level["trials"][index]
        depth = level["depth_mm"]
        thickness = depth - (levels[i - 1]["depth_mm"] if i else 0)
        stickout = tool["stickout_mm"] - tool["holder_clearance_mm"]
        if stickout < thickness:
            return None, {"level": i, "shortfall_mm": thickness - stickout}
        r = tool["cutter_radius_mm"]
        rect = level["rect_mm"]
        margins = []
        for j, earlier in enumerate(plan):
            outer = levels[j]["rect_mm"]
            prior_r = tools[earlier["tool_index"]]["cutter_radius_mm"]
            # The entire next opening must have been cleared above it.
            # Otherwise shoulder losses and layer volumes cannot be separated.
            if _clearance(outer, prior_r, rect, 0) < EPS:
                return None, {"level": i, "obstructed_by": j}
            if depth - stickout > (levels[j - 1]["depth_mm"] if j else 0):
                holder = tool["holder_radius_mm"] + tool["holder_clearance_mm"]
                margin = _clearance(outer, prior_r, rect, r) - holder
                margins.append({"level": j, "clearance_mm": margin})
                if margin < EPS:
                    return None, {
                        "level": i,
                        "holder_level": j,
                        "clearance_mm": margin,
                        "tool_index": index,
                        "opening_tool_index": earlier["tool_index"],
                    }
        if trial["status"] != "pass":
            return None, {"level": i, "entry_status": trial["status"]}
        residual = trial["residual_mm3"] / thickness
        fraction = 1 - residual / level["floor_area_mm2"]
        if not 0 < fraction < 1:
            raise ValueError("unresolved shoulder loss")
        if fraction < query["minimum_floor_fraction"]:
            return None, {"level": i, "fraction": fraction}
        plan.append(
            {
                "level": i,
                "tool_index": index,
                "depth_mm": depth,
                "thickness_mm": thickness,
                "holder_margins": margins,
                "fraction": fraction,
                "residual_mm2": residual,
                "new_mm3": trial["removed_mm3"],
                "layer_residual_mm3": trial["residual_mm3"],
            }
        )
    return plan, None


def plan(row, query, bounds, facts):
    total = _verify(row, query, bounds, facts)
    levels = row["levels"]
    tools = query["tools"]
    best = None
    defect = None
    for indices in product(range(len(tools)), repeat=len(levels)):
        sequence, issue = _sequence(levels, indices, query)
        if sequence:
            residual = math.fsum(s["layer_residual_mm3"] for s in sequence)
            if residual > query.get("maximum_residual_mm3", math.inf):
                issue = {"residual_mm3": residual, "level": len(levels) - 1}
        if issue:
            if defect is None or _priority(issue) > _priority(defect):
                defect = issue
            continue
        score = (
            len(set(indices)),
            sum(a != b for a, b in pairwise(indices)),
            residual,
            indices,
        )
        if best is None or score < best[0]:
            best = score, sequence
    base = {
        "side": row["side"],
        "levels": levels,
        "floor_count": len(levels),
        "projected_stock_mm3": total,
    }
    # The complete witness stays in the worker report for offline review.
    for level in levels:
        for trial in level["trials"]:
            trial.pop("entry_check", None)
            trial.pop("tool", None)
    if best is None:
        unknown = any(t["status"] == "unverified" for l in levels for t in l["trials"])
        return {**base, "status": "unverified" if unknown else "fail", "defect": defect}
    score, sequence = best
    targets = []
    for i, s in enumerate(sequence):
        target = _entry(row["side"], bounds, levels[i], tools[s["tool_index"]])
        targets.append({**target, "id": f"level_{i}"})
        s["residual_mm3"] = math.fsum(
            t["layer_residual_mm3"] for t in sequence[: i + 1]
        ) + math.fsum(t["new_mm3"] + t["layer_residual_mm3"] for t in sequence[i + 1 :])
    suggested = {"access": targets, "max_directions": 1}
    milling.contract(suggested, {}, bounds)
    summary = {
        "fraction": min(s["fraction"] for s in sequence),
        "residual_mm3": score[2],
        "residual_mm2": math.fsum(s["residual_mm2"] for s in sequence),
        "tool_changes": score[1],
    }
    return {
        **base,
        "status": "pass",
        "plan": sequence,
        "summary": summary,
        "suggested": suggested,
    }


def _priority(issue):
    # A complete sequence that only misses the volume cap is more useful
    # than a different sequence which stops at an obstructed entry.
    return (
        issue["level"],
        "residual_mm3" in issue,
        "holder_level" in issue,
        issue.get("clearance_mm", 0) - issue.get("residual_mm3", 0),
    )


def source_floor(shape, report, bounds):
    """Bind a named box cut to the outer opening, not just its area."""
    axis, sign, axes = _frame(report["side"])
    levels = report["levels"]
    rect = [shape[j + 1] for j in axes] + [shape[j + 1] + shape[j + 4] for j in axes]
    low = shape[axis + 1]
    high = low + shape[axis + 4]
    floor = low if sign > 0 else high
    plane = bounds[axis + 3 * (sign > 0)]
    if (
        shape[0] != "box"
        or not low <= plane <= high
        or math.dist(rect, levels[0]["rect_mm"]) > EPS
        or abs(sign * (plane - floor) - levels[0]["depth_mm"]) > EPS
    ):
        raise ValueError("expected the measured mouth cut")
    result = {
        "status": report["status"],
        "side": report["side"],
        "floor_mm": floor,
        "lower_levels": [[l["depth_mm"], *l["rect_mm"]] for l in levels[1:]],
    }
    if report["status"] == "pass":
        return {**result, **report["summary"], "plan": report["plan"]}
    return {**result, "defect": report["defect"], "mouth_mm": rect}


def _shift(value, amount):
    if not amount:
        return value
    if isinstance(value, str):
        return f"=({value[1:]}){amount:+.9f}"
    return value + amount


def widen(shape, failed, tools):
    """Enlarge only the required flanks using worst sampled holder shortfalls."""
    offsets = [0.0] * 4
    side = failed[0]["side"]
    _, _, axes = _frame(side)
    for floor in failed:
        issue = floor["defect"]
        if issue.get("holder_level") != 0 or floor["side"] != side:
            return
        tool = tools[issue["tool_index"]]
        clearance = (
            tool["holder_radius_mm"]
            + tool["holder_clearance_mm"]
            - tool["cutter_radius_mm"]
        )
        outer = floor["mouth_mm"]
        inner = floor["lower_levels"][issue["level"] - 1][1:]
        for k in range(4):
            gap = (inner[k] - outer[k]) * (1 if k < 2 else -1)
            offsets[k] = max(offsets[k], clearance - gap)
    for allowance in (0.05, 0.25, 0.5):
        extension = [round(x + allowance, 9) if x > 0 else 0 for x in offsets]
        if not any(extension):
            return
        candidate = shape.copy()
        for k, j in enumerate(axes):
            candidate[j + 1] = _shift(shape[j + 1], -extension[k])
            candidate[j + 4] = _shift(shape[j + 4], extension[k] + extension[k + 2])
        yield {"mouth_extension_mm": extension}, candidate
