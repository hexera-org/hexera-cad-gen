"""Axial line/arc pocket trees. Measure stock once per parent-to-floor layer."""

import math
from functools import cache
from itertools import pairwise, permutations, product

import gmsh
import numpy as np

from .. import arcs, sketch
from ..inspect import occupancy
from ..program import number
from ..strict import key
from . import milling, pockets, reach, remnants, stages, stepped

EPS = stepped.EPS
MAX_NODES = 4
MAX_ENTRIES = 24


def _frame(side, bounds):
    axis, sign, axes = stepped._frame(side)
    normal = np.eye(3)[axis] * sign
    basis = np.column_stack((np.eye(3)[axes[0]], sign * np.eye(3)[axes[1]]))
    return normal, basis, sign * bounds[axis + 3 * (sign > 0)]


def _reverse(loop):
    return [arcs.Edge(e.b, e.a, -e.bulge) for e in reversed(loop)]


def _encode(loops):
    return [
        [[float(e.a[0]), float(e.a[1]), float(e.bulge)] for e in loop] for loop in loops
    ]


def _decode(data):
    if (
        not 1 <= len(data) <= sketch.MAX_LOOPS
        or sum(map(len, data)) > sketch.MAX_VERTICES
    ):
        raise ValueError("invalid cavity contours")
    loops = []
    for ring in data:
        points = np.array([[number(x), number(y)] for x, y, _ in ring])
        loops.append(
            [
                arcs.Edge(a, b, number(v[2]))
                for (a, b), v in zip(sketch.segments(points), ring, strict=True)
            ]
        )
    return loops


def _wire(parts):
    """Orient CCW. Wall normal points into an opening and out of an island."""
    loop = [e for e, _ in parts]
    sense = 1 if arcs.area(loop) > 0 else -1
    if all(math.dist(e.left * sense, n) <= 1e-7 for e, n in parts):
        opening = True
    elif all(math.dist(-e.left * sense, n) <= 1e-7 for e, n in parts):
        opening = False
    else:
        raise ValueError("inconsistent wall orientation")
    loop = reach._closed(loop if sense > 0 else _reverse(loop))
    start = min(range(len(loop)), key=lambda j: tuple(loop[j].a))
    return loop[start:] + loop[:start], opening


def _recognize(bounds):
    model = gmsh.model
    planes = []
    mouths = []
    for face in model.getEntities(2):
        if model.getType(*face) != "Plane":
            continue
        n = model.getNormal(face[1], [0, 0])
        i = int(np.argmax(abs(n)))
        if np.linalg.norm(np.delete(n, i)) > 1e-9:
            continue
        side = "xyz"[i] + ("max" if n[i] > 0 else "min")
        normal, _, plane = _frame(side, bounds)
        depth = float(plane - normal @ model.occ.getCenterOfMass(*face))
        if abs(depth) < EPS and len(model.occ.getCurveLoops(face[1])[1]) > 1:
            mouths.append((face, side))
        elif depth >= sketch.MINIMUM:
            planes.append((face, side, depth))
    ((mouth, side),) = mouths
    _, basis, _ = _frame(side, bounds)
    _, (rim, root) = pockets.floor_wires(mouth, basis)
    opening, inward = _wire(rim)
    if not inward:
        raise ValueError("unsupported rim")
    # Match opposite ends of the same walls, not face centroids or Z order.
    floors = {}
    for face, direction, depth in planes:
        if direction != side:
            continue
        (outer, walls), *inner = pockets.floor_wires(face, basis)
        outline, inward = _wire(outer)
        if not inward:
            continue  # boss top; retained stock is checked independently below
        children = []
        islands = []
        for parts, tags in inner:
            loop, hole = _wire(parts)
            if hole:
                children.append((loop, tags))
            else:
                islands.append(_reverse(loop))
        ident = frozenset(walls)
        if ident in floors:
            raise ValueError("ambiguous wall set")
        floors[ident] = (depth, [outline, *islands], children, model.occ.getMass(*face))
    if not 2 <= len(floors) <= MAX_NODES:
        raise ValueError("unsupported tree size")
    nodes = []
    pending = [(-1, opening, root)]
    while pending:
        parent, loop, walls = pending.pop(0)
        depth, loops, children, area = floors.pop(frozenset(walls))
        if not reach._same_boundary([loop], [loops[0]]):
            raise ValueError("wall end trims disagree")
        children.sort(key=lambda item: _encode([item[0]]))
        pending.extend((len(nodes), child, tags) for child, tags in children)
        nodes.append(
            {
                "parent": parent,
                "depth_mm": depth,
                "floor_area_mm2": area,
                "contours": _encode(loops),
            }
        )
    if floors:
        raise ValueError("unconnected floors")
    return side, nodes


def _layers(side, nodes, bounds):
    if side not in milling.SIDES or not 2 <= len(nodes) <= MAX_NODES:
        raise ValueError("invalid tree")
    normal, basis, plane = _frame(side, bounds)
    loops = [_decode(n["contours"]) for n in nodes]
    layers = []
    for i, node in enumerate(nodes):
        parent = node["parent"]
        if type(parent) is not int or not (-1 if i == 0 else 0) <= parent < i:
            raise ValueError("invalid parent")
        depth = number(node["depth_mm"])
        top = nodes[parent]["depth_mm"] if i else 0
        thickness = depth - top
        if (
            thickness < sketch.MINIMUM
            or depth >= bounds["xyz".index(side[0]) + 3] - bounds["xyz".index(side[0])]
        ):
            raise ValueError("invalid layer depth")
        origin = normal * (plane - depth)
        shape = pockets.profile_shape(loops[i], origin, normal, basis[:, 0], thickness)
        exposed = loops[i] + [
            _reverse(loops[j][0]) for j, n in enumerate(nodes) if n["parent"] == i
        ]
        # Validating the exposed face also checks sibling separation and that
        # each opening is strictly inside its parent, away from retained stock.
        pockets.profile_shape(exposed, origin, normal, basis[:, 0], thickness)
        stages._close(reach._area(exposed), node["floor_area_mm2"])
        layers.append((loops[i], shape, reach._area(loops[i]) * thickness))
    return layers


def _sweep(loops, r):
    swept = []
    centers = []
    coverage = reach.measure(loops, r, r, collect=swept, collect_centers=centers)
    coverage["holder_limited"] = False
    # A near-wall plunge can be blocked even when the center entry clears.
    # For one region prefer the more interior witness, but never substitute
    # a centroid in an island, outside a reentrant floor or across a split.
    if coverage["center_components"] == 1:
        vertices = np.array([e.a for ring in centers for e in ring])
        middle = (vertices.min(axis=0) + vertices.max(axis=0)) / 2
        points = np.array([coverage["entries_uv"][0], middle])
        old, new = arcs.signed_distance(points, centers)
        if new > old and arcs.signed_distance(points, loops)[1] >= r:
            coverage["entries_uv"] = [middle.tolist()]
    return coverage, centers, swept


def _targets(coverage, tool, side, bounds, depth, node):
    normal, basis, plane = _frame(side, bounds)
    return [
        {
            **tool,
            "id": f"node_{node}_{i}",
            "from": [side],
            "tip_mm": (normal * (plane - depth) + basis @ uv).tolist(),
        }
        for i, uv in enumerate(coverage["entries_uv"])
    ]


def inspect(query, facts, bounds, steps):
    side, nodes = _recognize(bounds)
    layers = _layers(side, nodes, bounds)
    (body,) = gmsh.model.getEntities(3)
    stock = ["box", *bounds[:3], *(bounds[j + 3] - bounds[j] for j in range(3))]
    _, material, missing = occupancy(body, stock, [shape for _, shape, _ in layers])
    stages._close(material, facts["volume_mm3"])
    if missing:
        raise ValueError("unmodeled stock removal")
    budget = MAX_ENTRIES
    for i, (node, (loops, shape, volume)) in enumerate(zip(nodes, layers, strict=True)):
        _, capacity, blocked = occupancy(body, shape, void_bounds=bounds)
        stages._close(capacity, volume)
        if blocked:
            raise ValueError("obstructed cavity")
        node.update(stock_mm3=capacity, blocked_mm3=blocked, trials=[])
        footprints = {}
        for j, tool in enumerate(query["tools"]):
            trial = {"status": "unverified"}
            node["trials"].append(trial)
            if tool["stickout_mm"] - tool["holder_clearance_mm"] < shape[4]:
                trial.update(status="fail", short_reach=True)
                continue
            try:
                c, _, swept = _sweep(loops, tool["cutter_radius_mm"])
                targets = _targets(c, tool, side, bounds, node["depth_mm"], i)
                if len(targets) > budget:
                    continue
                budget -= len(targets)
                policy = milling.contract({"access": targets}, {}, bounds)
                check = milling.inspect(policy, facts, bounds, steps)
                if check["status"] != "pass":
                    trial["status"] = check["status"]
                    continue
                milling.validate_pass(policy, facts, bounds, check)
                partition = stages.partition(
                    loops, {0: swept}, shape[4], locate=query.get("residual_map", False)
                )
                trial.update(
                    status="pass", tool=tool, entry_check=check, coverage=c, **partition
                )
                footprints[j] = swept
            except (ValueError, ArithmeticError):
                continue
        if "roughing_radius_mm" in query and len(footprints) > 1:
            node.update(stages.partition(loops, footprints, shape[4]))
    return {
        "side": side,
        "nodes": nodes,
        "material_mm3": material,
        "missing_mm3": missing,
        "routes_budgeted": MAX_ENTRIES - budget,
    }


def _gap(outer, inner):
    """Minimum boundary separation for strict inclusion, negative on violation.

    With no intersections, parity is constant on each boundary. Test both
    directions so an entire island surrounded by the inner fill cannot hide.
    """
    if np.any(
        arcs.signed_distance(np.array([l[0].a for l in inner]), outer) <= EPS
    ) or np.any(arcs.signed_distance(np.array([l[0].a for l in outer]), inner) >= -EPS):
        return -EPS
    gap = math.inf
    for a in (e for loop in outer for e in loop):
        for b in (e for loop in inner for e in loop):
            # The endpoints of every finite trim occur as the start of
            # another trim. Also check all interior extrema/intersections.
            gap = min(gap, float(a.distance(b.a)), float(b.distance(a.a)))
            first, second = (b, a) if a.bulge and not b.bulge else (a, b)
            for p, q in arcs._critical(first, second):
                if first.distance(p) < reach.EPS and second.distance(q) < reach.EPS:
                    gap = min(gap, math.dist(p, q))
            if gap <= EPS:
                return -EPS
    return gap


def _verify(row, query, bounds, facts):
    nodes, side = row["nodes"], row["side"]
    layers = _layers(side, nodes, bounds)
    if not facts or facts["shells"] != 1 or row["missing_mm3"] != 0:
        raise ValueError("unverified cavity stock")
    stages._close(row["material_mm3"], facts["volume_mm3"])
    total = math.fsum(n["stock_mm3"] for n in nodes)
    stages._close(
        total + row["material_mm3"],
        math.prod(bounds[i + 3] - bounds[i] for i in range(3)),
    )
    options = []
    budget = 0
    for i, (node, (loops, shape, volume)) in enumerate(zip(nodes, layers, strict=True)):
        stages._close(node["stock_mm3"], volume)
        if node["blocked_mm3"] != 0:
            raise ValueError("occupied layer")
        choices = {}
        coverage = {}
        for j, (trial, tool) in enumerate(
            zip(node["trials"], query["tools"], strict=True)
        ):
            if trial["status"] in ("fail", "unverified"):
                continue
            if (
                trial["status"] != "pass"
                or key(tool) != key(trial["tool"])
                or tool["stickout_mm"] - tool["holder_clearance_mm"] < shape[4]
            ):
                raise ValueError("invalid cavity tool")
            # Rebuild offsets from the reported trims; never trust a union
            # fraction, entry position, or holder margin supplied by a trial.
            c, centers, swept = _sweep(loops, tool["cutter_radius_mm"])
            if key(c) != key(trial["coverage"]):
                raise ValueError("inconsistent sweep")
            targets = _targets(c, tool, side, bounds, node["depth_mm"], i)
            budget += len(targets)
            policy = milling.contract({"access": targets}, {}, bounds)
            milling.validate_pass(policy, facts, bounds, trial["entry_check"])
            volumes = stages._validate(trial, {0: c}, [tool], shape[4], volume)
            coverage[j] = c
            left = volumes.get(0, 0.0)
            residual = left / shape[4]
            fraction = 1 - residual / node["floor_area_mm2"]
            if (fraction == 1 and left) or fraction > 1:
                raise ValueError("unresolved cavity residual")
            if query.get("single_entry") and len(targets) != 1:
                continue
            choices[j] = (
                {
                    "level": i,
                    "tool_index": j,
                    "depth_mm": node["depth_mm"],
                    "thickness_mm": shape[4],
                    "fraction": fraction,
                    "residual_mm2": residual,
                    "layer_residual_mm3": left,
                    "new_mm3": volumes[1],
                },
                targets,
                centers,
                swept,
            )
        if "roughing_radius_mm" in query and len(coverage) > 1:
            # Check the joint partition against each independent trial. Fully
            # clear rolling disks must nest, so the final sweep is the union.
            joint = stages._validate(node, coverage, query["tools"], shape[4], volume)
            for j, (stage, *_) in choices.items():
                left = math.fsum(v for m, v in joint.items() if not m & (1 << j))
                stages._close(left, stage["layer_residual_mm3"])
                stages._close(volume - left, stage["new_mm3"])
        options.append(choices)
    if (
        type(row["routes_budgeted"]) is not int
        or not budget <= row["routes_budgeted"] <= MAX_ENTRIES
    ):
        raise ValueError("invalid entry budget")
    return total, options, layers


def _ancestors(nodes, i):
    i = nodes[i]["parent"]
    while i >= 0:
        yield i
        i = nodes[i]["parent"]


def _increment(choices, passes):
    last = choices[passes[-1]][0]
    if len(passes) == 1:
        return last["new_mm3"]
    first = choices[passes[0]][0]
    return first["layer_residual_mm3"] - last["layer_residual_mm3"]


def _passes(choices, query):
    cutoff = query.get("roughing_radius_mm")
    tools = query["tools"]
    for finish, (stage, *_) in choices.items():
        if stage["fraction"] < query["minimum_floor_fraction"]:
            continue
        yield (finish,)
        if (
            cutoff is None
            or query.get("single_entry")
            or tools[finish]["cutter_radius_mm"] >= cutoff
        ):
            continue
        for rough, (first, *_) in choices.items():
            if tools[rough]["cutter_radius_mm"] < cutoff:
                continue
            extra = first["layer_residual_mm3"] - stage["layer_residual_mm3"]
            if extra > 1e-7 and not math.isclose(
                first["new_mm3"], stage["new_mm3"], rel_tol=1e-8
            ):
                yield rough, finish


def plan(row, query, bounds, facts):
    total, options, layers = _verify(row, query, bounds, facts)
    nodes = row["nodes"]
    tools = query["tools"]
    ids = range(len(nodes))
    passes = [list(_passes(choices, query)) for choices in options]
    cutoff = query.get("roughing_radius_mm")
    orders = [
        p
        for p in permutations(ids)
        if all(p.index(j) < p.index(i) for i in ids for j in _ancestors(nodes, i))
    ]
    base = {
        "floor_count": len(nodes),
        "side": row["side"],
        "projected_stock_mm3": total,
        "orders_considered": len(orders),
        "nodes": [
            {
                "parent": n["parent"],
                "depth_mm": n["depth_mm"],
                "floor_area_mm2": n["floor_area_mm2"],
                "stock_mm3": n["stock_mm3"],
                "islands": len(n["contours"]) - 1,
                "eligible_tools": [p[0] for p in passes[i] if len(p) == 1],
                **({"contours_uv": n["contours"]} if query.get("residual_map") else {}),
            }
            for i, n in enumerate(nodes)
        ],
    }
    unknown = any(t["status"] == "unverified" for n in nodes for t in n["trials"])
    failure = {**base, "status": "unverified" if unknown else "fail"}
    for i in ids:
        if not passes[i]:
            return {**failure, "defect": {"level": i, "no_eligible_tool": True}}
    gaps = {}

    def check(i, j, a, b):
        # i is the deeper child and j is an ancestor, never a sibling.
        prior = options[j][b][3]
        opening = (i, j, b)
        if opening not in gaps:
            gaps[opening] = _gap(prior, [layers[i][0][0]])
        if gaps[opening] <= EPS:
            return {"level": i, "obstructed_by": j}, None
        tool = tools[a]
        holder_depth = nodes[i]["depth_mm"] - (
            tool["stickout_mm"] - tool["holder_clearance_mm"]
        )
        parent = nodes[j]["parent"]
        if holder_depth <= (nodes[parent]["depth_mm"] if parent >= 0 else 0):
            return None, None
        identity = (i, j, b, a)
        if identity not in gaps:
            gaps[identity] = _gap(prior, options[i][a][2])
        margin = gaps[identity] - (
            tool["holder_radius_mm"] + tool["holder_clearance_mm"]
        )
        if margin < EPS:
            return {
                "level": i,
                "holder_level": j,
                "tool_index": a,
                "clearance_mm": margin,
            }, None
        return None, {"level": j, "clearance_mm": margin}

    @cache
    def mapped(i, a):
        stage, _, _, swept = options[i][a]
        groups = []
        parts = remnants.locate(
            layers[i][0],
            swept,
            nodes[i]["trials"][a]["fragments"],
            _frame(row["side"], bounds),
            stage,
            collect=groups,
        )
        return parts, groups

    def locate(i, a):
        return mapped(i, a)[0]

    best = None
    limit = query.get("maximum_remnant_mm3")
    closest = None
    over_limit = None
    defect = None
    dependencies = [(i, j) for i in ids for j in _ancestors(nodes, i)]
    for indices in product(*passes):
        margins = {(i, a): [] for i in ids for a in indices[i]}
        issue = None
        for i, j in dependencies:
            for a in indices[i]:
                issue, margin = check(i, j, a, indices[j][-1])
                if issue:
                    break
                if margin:
                    margins[i, a].append(margin)
            if issue:
                break
        if issue:
            if defect is None:
                defect = issue
            continue
        residual = math.fsum(
            options[i][indices[i][-1]][0]["layer_residual_mm3"] for i in ids
        )
        largest = 0.0
        if limit is not None:
            largest = max(
                (r["volume_mm3"] for i in ids for r in locate(i, indices[i][-1])),
                default=0.0,
            )
        if residual > query.get("maximum_residual_mm3", math.inf) or (
            limit is not None and largest > limit
        ):
            miss = (max(0.0, largest - limit) if limit is not None else 0.0, residual)
            if closest is None or miss < closest:
                closest = miss
                defect = {"residual_mm3": residual}
                if limit is not None:
                    defect["largest_remnant_mm3"] = largest
                over_limit = indices
            continue
        fine = math.fsum(
            _increment(options[i], p)
            for i, p in enumerate(indices)
            if cutoff is not None and tools[p[-1]]["cutter_radius_mm"] < cutoff
        )
        for order in orders:
            route = [a for i in order for a in indices[i]]
            changes = sum(a != b for a, b in pairwise(route))
            cost = (len(set(route)), changes)
            if cutoff is None:
                rank = (*cost, residual)
            elif limit is None:
                rank = (residual, fine, *cost, len(route))
            else:
                # With explicit local tolerances, avoid extra fine work
                # solely to improve an already acceptable corner.
                rank = (fine, *cost, len(route), residual)
            score = (rank, order, indices)
            if best is None or score < best[0]:
                best = score, margins, changes, residual, fine
    if not best:
        if over_limit and query.get("residual_map"):
            defect["layers"] = [
                {"level": i, "tool_index": p[-1], "remnants": locate(i, p[-1])}
                for i, p in enumerate(over_limit)
            ]
        return {**failure, "defect": defect}
    (_, order, indices), margins, changes, residual, fine = best
    sequence = []
    targets = []
    for i in order:
        for a in indices[i]:
            stage, entries, _, _ = options[i][a]
            step = {**stage, "holder_margins": margins[i, a]}
            if query.get("residual_map"):
                step["remnants"] = locate(i, a)
            if len(indices[i]) == 2:
                if a == indices[i][0]:
                    # Child openings may still contain stock after roughing;
                    # exposed-floor fractions only apply to completed layers.
                    del step["fraction"]
                    step["pass"] = "rough"
                    entries = [{**e, "id": "rough_" + e["id"]} for e in entries]
                else:
                    step.update(
                        {
                            "pass": "finish",
                            "new_mm3": _increment(options[i], indices[i]),
                        }
                    )
                    if limit is not None:
                        step["corrections"] = remnants.corrections(
                            mapped(i, indices[i][0]), mapped(i, a), step["new_mm3"]
                        )
            targets.extend(entries)
            sequence.append(step)
    for k, stage in enumerate(sequence):
        stage["residual_mm3"] = residual + math.fsum(
            s["new_mm3"] for s in sequence[k + 1 :]
        )
    suggested = {"access": targets, "max_directions": 1}
    milling.contract(suggested, {}, bounds)
    completed = [s for s in sequence if "fraction" in s]
    summary = {
        "fraction": min(s["fraction"] for s in completed),
        "residual_mm2": math.fsum(s["residual_mm2"] for s in completed),
        "residual_mm3": residual,
        "tool_changes": changes,
    }
    if cutoff is not None:
        summary.update(fine_cut_mm3=fine, operations=len(sequence))
    if query.get("residual_map"):
        final = [r for step in completed for r in step["remnants"]]
        stages._close(math.fsum(r["volume_mm3"] for r in final), residual)
        summary.update(
            remnant_count=len(final),
            largest_remnant_mm3=max((r["volume_mm3"] for r in final), default=0.0),
        )
    return {
        **base,
        "status": "pass",
        "plan": sequence,
        "summary": summary,
        "suggested": suggested,
    }
