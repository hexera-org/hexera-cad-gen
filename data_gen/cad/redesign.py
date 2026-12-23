"""Bounded, public pocket redesign. Source proposals never substitute for STEP checks."""

import math
import subprocess
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations, pairwise, product

import numpy as np

from .. import arcs, privacy, sketch
from ..cases import measurement_key
from ..program import identifier
from ..run import attempt, write
from . import cavities, discovery, edits, explore, reach, repair, stepped
from .language import lower


def _polygon(shape):
    if shape[0] == "box":
        x, y, z, w, h, d = shape[1:]
        return ["profile", x, y, z, d, 4, 0, 0, w, 0, w, h, 0, h]
    return shape


def _contours(shape):
    if shape[0] in sketch.CURVED:
        return arcs.edges(shape)
    return [
        [arcs.Edge(a, b, 0) for a, b in sketch.segments(loop)]
        for loop in sketch.loops(shape)
    ]


def _minus(value, radius):
    if not isinstance(value, str):
        return value - radius
    # Preserve a driving expression rather than freezing a nominal width.
    return f"=({value[1:]})-{radius}"


def _round_box(shape, r):
    x, y, z, w, h, d = shape[1:]
    u, v = _minus(w, r), _minus(h, r)
    b = math.tan(math.pi / 8)
    corners = [
        (r, 0, 0),
        (u, 0, b),
        (w, r, 0),
        (w, v, b),
        (u, h, 0),
        (r, h, b),
        (0, v, 0),
        (0, r, b),
    ]
    return [
        "arcprofile",
        x,
        y,
        z,
        d,
        len(corners),
        *(v for corner in corners for v in corner),
    ]


def _rolled(shape, radius):
    # Reuse the measured reach construction with a slight allowance, so
    # the chosen cutter has positive clearance even in a tangent corner.
    contours, _, swept = reach.footprint(_contours(shape), radius, radius)
    if len(swept) != len(contours) or sum(arcs.area(loop) > 0 for loop in swept) != 1:
        raise ValueError("opening would delete an island or split the pocket")
    swept.sort(key=lambda loop: -arcs.area(loop))
    header = sketch.header(shape)
    result = ["arcprofile3d" if header == 11 else "arcprofile", *shape[1:header]]
    for loop in swept:
        result.append(len(loop))
        for edge in loop:
            result.extend([*edge.a.tolist(), float(edge.bulge)])
    sketch.validate(["arcprofile", 0, 0, 0, 1, *result[header:]])
    return result


def _channel(shape, diameter, witness):
    """Find facing walls near a missed boundary, including walls on an island."""
    contours = _contours(shape)
    edges = contours[0]
    options = []
    pairs = [(0, i, j) for i, j in combinations(range(len(edges)), 2)]
    for ring, inner in enumerate(contours[1:], 1):
        pairs.extend(
            (ring, i, j) for i, j in product(range(len(edges)), range(len(inner)))
        )
    for ring, i, j in pairs:
        a, b = edges[i], contours[ring][j]
        if (
            abs(sketch.cross(a.unit, b.unit)) > 1e-9
            or a.unit @ b.unit >= 0
            or (
                not ring
                and any(
                    abs(e.unit @ edges[(k + s) % len(edges)].unit) > 1e-9
                    for k, e in ((i, a), (j, b))
                    for s in (-1, 1)
                )
            )
        ):
            continue
        gap = float((b.a - a.a) @ a.left)
        if not sketch.MINIMUM < gap < diameter:
            continue
        lo, hi = sorted((p - a.a) @ a.unit for p in (b.a, b.b))
        start, end = max(0, lo), min(a.length, hi)
        if end - start < sketch.MINIMUM:
            continue
        # Do not mistake two nearby walls separated by solid for a channel.
        midpoint = a.a + (start + end) / 2 * a.unit + gap / 2 * a.left
        if arcs.signed_distance(midpoint[None, :], contours)[0] < gap / 2 - 1e-7:
            continue
        options.append((math.dist(witness, midpoint), gap, ring, i, j))
    if not options:
        return None
    _, gap, ring, i, j = min(options)
    return gap, ring, i, j


def _widen(shape, channel, width):
    gap, ring, i, j = channel
    loops = sketch.loops(shape)
    edges = _contours(shape)[0]
    if ring:
        # Translate the entire island, never scale it or silently remove it.
        loops[ring] += edges[i].left * (width - gap)
    else:
        for index in (i, j):
            for k in (index, (index + 1) % len(edges)):
                loops[0][k] -= edges[index].left * ((width - gap) / 2)
    result = shape[: sketch.header(shape)]
    for loop in loops:
        result.extend([len(loop), *loop.ravel().tolist()])
    return result


def proposals(shape, radius, defect):
    """At most three source changes; preserve the cut's frame and depth expressions."""
    if shape[0] == "box":
        for extra in (0.05, 0.25, 0.5):
            yield {"round_mm": radius + extra}, _round_box(shape, radius + extra)
        return
    channel = _channel(shape, 2 * radius, defect["missed_uv"])
    if channel and (
        defect["entries"] > 1
        or channel[1]
        or defect["missed_distance_mm"] > radius * (math.sqrt(2) - 1) + 1e-6
    ):
        for extra in (0.05, 0.25):
            try:
                width = 2 * radius + (0.2 if extra == 0.05 else 0.6)
                outline = _widen(shape, channel, width)
                # Validate local geometry without resolving the placement or depth.
                sketch.validate(
                    ["profile", 0, 0, 0, 1, *outline[sketch.header(outline) :]]
                )
                details = {"passage_mm": width}
                if channel[1]:
                    details.update(island=channel[1], shift_mm=width - channel[0])
                if extra == 0.05:
                    yield details, outline
                rounded = _rolled(outline, radius + extra)
            except (ValueError, ArithmeticError):
                continue
            yield {**details, "round_mm": radius + extra}, rounded
    else:
        for extra in (0.05, 0.25, 0.5):
            try:
                rounded = _rolled(shape, radius + extra)
            except (ValueError, ArithmeticError):
                continue
            yield {"round_mm": radius + extra}, rounded


def _matches(loops, shape, floor, axis, measured):
    """Match every finite line/arc trim in world space, ignoring wire order."""
    basis = sketch.frame(shape)[:, :2]
    pending = list(measured)
    for loop in loops:
        for edge in loop:
            points = []
            for uv in (edge.a, edge.mid, edge.b):
                p = shape[1:4] + basis @ uv
                p[axis] = floor
                points.append(p)
            matches = [
                j
                for j, span in enumerate(pending)
                if len(span) == 3
                and any(
                    all(
                        math.dist(a, b) <= 1e-6
                        for a, b in zip(points, order, strict=True)
                    )
                    for order in (span, span[::-1])
                )
            ]
            if len(matches) != 1:
                return False
            pending.pop(matches[0])
    return not pending


def _holder_wall(outer, child, issue, tool, to_local):
    """Explain a measured holder deficit by one finite, straight flank."""
    ring = cavities._decode(child["contours_uv"])[0]
    if (
        child["parent"] != 0
        or len(ring) != 4
        or any(
            e.bulge or abs(e.unit @ ring[j - 1].unit) > 1e-9 for j, e in enumerate(ring)
        )
    ):
        return None
    points = np.array([to_local(e.a) for e in ring])
    required = (
        tool["holder_radius_mm"]
        + tool["holder_clearance_mm"]
        - tool["cutter_radius_mm"]
    )
    matches = []
    for j, e in enumerate(outer):
        if any(
            abs(e.unit @ outer[k].unit) > 1e-9 for k in (j - 1, (j + 1) % len(outer))
        ):
            continue
        along = (points - e.a) @ e.unit
        gaps = (points - e.a) @ e.left
        gap = float(min(gaps))
        if (
            min(along) > 0
            and max(along) < e.length
            and gap > 0
            and np.count_nonzero(abs(gaps - gap) < 1e-7) == 2
            and abs(gap - required - issue["clearance_mm"]) < 1e-7
        ):
            matches.append(j)
    return matches[0] if len(matches) == 1 else None


def _relieve(shape, failed, *, offsets=None):
    walls = {f.get("wall") for f in failed}
    if None in walls or len(walls) != 1 or len({f["side"] for f in failed}) != 1:
        return
    (j,) = walls
    deficit = max(-f["defect"]["clearance_mm"] for f in failed)
    outer = _contours(shape)[0]
    edge = outer[j]
    if offsets is None:
        offsets = [round(deficit + allowance, 9) for allowance in (0.05, 0.25, 0.5)]
    for offset in offsets:
        candidate = shape.copy()
        for k in (j, (j + 1) % len(outer)):
            start = sketch.header(shape) + 1 + 2 * k
            candidate[start : start + 2] = (outer[k].a - offset * edge.left).tolist()
        yield (
            {"wall": j, "extension_mm": offset, "length_mm": float(edge.length)},
            candidate,
        )


def _tree_floor(shape, report, bounds, query, relief=False):
    """Bind the named cut to the entire measured opening, including islands."""
    if report["status"] not in ("pass", "fail"):
        raise ValueError("unverified tree")
    nodes = report["nodes"]
    mouth = nodes[0]
    side = report["side"]
    normal, basis, plane = cavities._frame(side, bounds)
    axis = "xyz".index(side[0])
    floor = float(normal[axis] * (plane - mouth["depth_mm"]))
    shape = _polygon(shape)
    frame = sketch.frame(shape)
    start = float(normal @ shape[1:4])
    end = start + float(normal @ frame[:, 2]) * shape[4]
    measured = cavities._decode(mouth["contours_uv"])
    spans = [
        [normal * (plane - mouth["depth_mm"]) + basis @ p for p in (e.a, e.mid, e.b)]
        for ring in measured
        for e in ring
    ]
    loops = _contours(shape)
    if (
        abs(abs(frame[axis, 2]) - 1) > 1e-10
        or max(start, end) < plane - 1e-6
        or abs(min(start, end) - plane + mouth["depth_mm"]) > 1e-6
        or not _matches(loops, shape, floor, axis, spans)
    ):
        raise ValueError("expected the complete measured cavity mouth")
    result = {
        "status": report["status"],
        "side": side,
        "floor_mm": floor,
        "depth_mm": mouth["depth_mm"],
        "islands": mouth["islands"],
    }
    if report["status"] == "pass":
        if relief:
            result["holder_margins"] = [
                {"child": p["level"], "tool_index": p["tool_index"], **margin}
                for p in report["plan"]
                for margin in p["holder_margins"]
            ]
        return {
            **result,
            **report["summary"],
            "tools": [p["tool_index"] for p in report["plan"]],
        }
    defect = report["defect"]
    if relief:
        result["defect"] = defect
        if defect.get("holder_level") == 0 and defect["clearance_mm"] <= 0:
            result["wall"] = _holder_wall(
                loops[0],
                nodes[defect["level"]],
                defect,
                query["tools"][defect["tool_index"]],
                lambda p: (
                    frame[:, :2].T
                    @ (basis @ p + normal * (plane - mouth["depth_mm"]) - shape[1:4])
                ),
            )
        return result
    result["corners"] = []
    if "layers" not in defect:
        return {**result, "defect": defect}
    result["largest_remnant_mm3"] = defect["largest_remnant_mm3"]
    limit = query["maximum_remnant_mm3"]
    for layer in defect["layers"]:
        for part in layer["remnants"]:
            if part["volume_mm3"] <= limit:
                continue
            if layer["level"] != 0 or len(part["source_spans"]) != 2:
                return {**result, "corners": []}
            # Only a pair of consecutive outer spans can identify a corner.
            ring = measured[0]
            (index,) = [
                j
                for j in range(len(ring))
                if sorted([[0, (j - 1) % len(ring)], [0, j]]) == part["source_spans"]
            ]
            (vertex,) = [
                j
                for j, e in enumerate(loops[0])
                if math.dist(basis.T @ (shape[1:4] + frame[:, :2] @ e.a), ring[index].a)
                <= 1e-6
            ]
            result["corners"].append(vertex)
            result["tool_index"] = layer["tool_index"]
    return result


def _round_mouth(shape, failed, tools):
    if not all(f["corners"] for f in failed) or len({f["side"] for f in failed}) != 1:
        return
    vertices = sorted({j for f in failed for j in f["corners"]})
    radius = max(tools[f["tool_index"]]["cutter_radius_mm"] for f in failed)
    for extra in (0.05, 0.25, 0.5):
        r = radius + extra
        if shape[0] == "box":
            if vertices != list(range(4)):
                return
            candidate = _round_box(shape, r)
        else:
            loops = _contours(shape)
            outer = loops[0]
            points = []
            for j, e in enumerate(outer):
                if j not in vertices:
                    points.append((*e.a, 0))
                    continue
                prev = outer[j - 1]
                if (
                    abs(prev.unit @ e.unit) > 1e-9
                    or sketch.cross(prev.unit, e.unit) <= 0
                ):
                    return
                points.extend(
                    [
                        (*(e.a - r * prev.unit), math.tan(math.pi / 8)),
                        (*(e.a + r * e.unit), 0),
                    ]
                )
            header = sketch.header(shape)
            candidate = [
                "arcprofile3d" if header == 11 else "arcprofile",
                *shape[1:header],
            ]
            for ring in [points, *[[(*e.a, 0) for e in loop] for loop in loops[1:]]]:
                candidate.extend([len(ring), *(float(v) for p in ring for v in p)])
        yield {"round_mm": r, "corners": vertices}, candidate


def _window_reach(windows, low, high, axis, sign, start):
    """Distance a rectangular face can sweep inside a union of boxes."""
    boxes = [(w[1:4], [w[i] + w[i + 3] for i in (1, 2, 3)]) for w in windows]
    # Window membership is constant inside each tile of the transverse face.
    tiles = []
    for j in range(3):
        if j == axis:
            continue
        cuts = sorted(
            {low[j], high[j]}
            | {p[j] for box in boxes for p in box if low[j] < p[j] < high[j]}
        )
        tiles.append([(j, a, b) for a, b in pairwise(cuts)])
    limit = math.inf
    for tile in product(*tiles):
        spans = []
        for lo, hi in boxes:
            if all(lo[j] <= a + 1e-9 and hi[j] >= b - 1e-9 for j, a, b in tile):
                spans.append(sorted(sign * (p[axis] - start) for p in (lo, hi)))
        reach = 0.0
        for a, b in sorted(spans):
            if a > reach + 1e-9:
                break
            reach = max(reach, b)
        limit = min(limit, reach)
    return round(float(limit), 9)


def _allocations(total, wall_limit, seat_limit):
    # Zero shares belong to the single-feature search. Use quarter points
    # for open ends rather than generating no-op edits.
    lo = max(0.0, round(total - seat_limit, 9))
    hi = min(total, wall_limit)
    if lo > hi:
        return []
    quarter = (hi - lo) / 4
    points = (lo or quarter, (lo + hi) / 2, hi if hi < total else hi - quarter)
    return sorted({round(p, 9) for p in points if 0 < round(p, 9) < total})


def _seat_binding(previous, seat, mouth_index, originals, grid, bounds, wall, windows):
    """Bind a movable box to the blocked leaf and a unique inward world axis."""
    failed = [f for _, _, f, _ in originals if f["status"] == "fail"]
    (level,) = {f["defect"]["level"] for f in failed}
    wall_limit = seat_limit = math.inf
    directions = set()
    seat_index = previous.index(seat)
    for values, (_, row, floor, _) in zip(grid, originals, strict=True):
        steps, sources = lower(previous, values, require_all=True)
        mouth = steps[sources.index(mouth_index)]["shape"]
        box = steps[sources.index(seat_index)]["shape"]
        nodes = row["discovery"]["nodes"]
        child = nodes[level]
        normal, basis, plane = cavities._frame(floor["side"], bounds)
        axis, _, axes = stepped._frame(floor["side"])
        low = np.array(box[1:4], float)
        high = low + box[4:7]
        depths = [plane - normal @ p for p in (low, high)]
        (ring,) = cavities._decode(child["contours"])
        corners = [
            basis.T @ p
            for p in product(*zip(low, high, strict=True))
            if p[axis] == low[axis]
        ]
        if (
            child["parent"] != 0
            or any(n["parent"] == level for n in nodes)
            or min(depths) > floor["depth_mm"] + 1e-7
            or abs(max(depths) - child["depth_mm"]) > 1e-7
            or len(ring) != 4
            or any(
                e.bulge or sum(math.dist(e.a, p) < 1e-7 for p in corners) != 1
                for e in ring
            )
        ):
            raise ValueError("expected the blocked rectangular leaf")
        frame = sketch.frame(mouth)[:, :2]
        edge = _contours(mouth)[0][wall]
        inward = frame @ edge.left
        (direction,) = [j for j in axes if abs(inward[j]) > 1 - 1e-12]
        sign = 1 if inward[direction] > 0 else -1
        directions.add((direction, sign))
        if windows:
            wall_boxes, seat_boxes = windows
            a, b = (mouth[1:4] + frame @ p for p in (edge.a, edge.b))
            # Only the material below the mouth floor moves with the seat.
            a[axis] = floor["floor_mm"]
            b[axis] = normal[axis] * plane
            low[axis], high[axis] = sorted(
                (a[axis], normal[axis] * (plane - child["depth_mm"]))
            )
            wall_limit = min(
                wall_limit,
                _window_reach(
                    wall_boxes,
                    np.minimum(a, b),
                    np.maximum(a, b),
                    direction,
                    -sign,
                    a[direction],
                ),
            )
            for face in (low, high):
                seat_limit = min(
                    seat_limit,
                    _window_reach(
                        seat_boxes, low, high, direction, sign, face[direction]
                    ),
                )
    ((direction, sign),) = directions
    return level, direction, sign, wall_limit, seat_limit


def _seat_moves(previous, seat, level, direction, sign, offsets):
    for offset in offsets:
        delta = sign * offset["extension_mm"]
        shape = seat["shape"].copy()
        shape[direction + 1] = stepped._shift(shape[direction + 1], delta)
        shift = [0.0] * 3
        shift[direction] = delta
        yield (
            {"relocated": seat["id"], "level": level, "shift_mm": shift},
            repair.patch(previous, [{**seat, "shape": shape}]),
        )


def _tree_unchanged(before, after, move=None, bounds=None):
    # A seat move must preserve even the mouth. Otherwise only its outer
    # wire may change, regardless of how wide the windows are.
    volume = None
    for i, (old, new) in enumerate(zip(before["nodes"], after["nodes"], strict=True)):
        if (
            old["parent"] != new["parent"]
            or abs(old["depth_mm"] - new["depth_mm"]) > 1e-6
        ):
            raise ValueError("changed cavity dependency or depth")
        start = 1 if i == 0 and not move else 0
        expected = cavities._decode(old["contours"])[start:]
        if move and i == move["level"]:
            _, basis, _ = cavities._frame(before["side"], bounds)
            delta = basis.T @ move["shift_mm"]
            (ring,) = expected
            expected = [[arcs.Edge(e.a + delta, e.b + delta, e.bulge) for e in ring]]
            distance = math.hypot(*delta)
            if distance >= min(e.length for e in ring):
                raise ValueError("unsupported seat displacement")
            (span,) = [e.length for e in ring[:2] if abs(e.unit @ delta) < 1e-8]
            volume = (
                span * distance * (old["depth_mm"] - before["nodes"][0]["depth_mm"])
            )
        if not reach._same_boundary(
            expected,
            cavities._decode(new["contours"])[start:],
        ):
            raise ValueError("changed protected cavity boundary")
    if move and volume is None:
        raise ValueError("missing relocated child")
    return volume


def _floor(case, row, source_index, relief=False, map_corners=False):
    """Bind the measured floor or tree mouth to the edited cut at this setting."""
    query = case["discover_access"]
    report = discovery.feedback(
        row["discovery"],
        query["tools"],
        case["spec"]["bounds"],
        case["steps"],
        query=query,
        facts=row["facts"],
    )
    if query.get("cavity_tree"):
        return _tree_floor(
            case["steps"][source_index]["shape"],
            report,
            case["spec"]["bounds"],
            query,
            relief and (not map_corners or report["status"] == "pass"),
        )
    if query.get("stepped"):
        if report["status"] not in ("pass", "fail"):
            raise ValueError("unverified stepped access")
        return stepped.source_floor(
            case["steps"][source_index]["shape"], report, case["spec"]["bounds"]
        )
    if (
        report["status"] not in ("pass", "fail")
        or report.get("floor_count") != 1
        or report["total"] != 1
        or report.get("occluded")
    ):
        raise ValueError("need one unobstructed pocket")
    feature = report["features"][0]
    (side,) = feature["tips"]
    shape = _polygon(case["steps"][source_index]["shape"])
    frame = sketch.frame(shape)
    axis = "xyz".index(side[0])
    if abs(abs(frame[axis, 2]) - 1) > 1e-10:
        raise ValueError("unsupported plane")
    at = shape[axis + 1]
    end = at + frame[axis, 2] * shape[4]
    floor = min(at, end) if side.endswith("max") else max(at, end)
    loops = _contours(shape)
    area = math.fsum(map(arcs.area, loops))
    if (
        abs(feature["tips"][side][axis] - floor) > 1e-6
        or len(loops) != feature["islands"] + 1
        or not math.isclose(area, feature["floor_area_mm2"], rel_tol=1e-8, abs_tol=1e-8)
        or not _matches(loops, shape, floor, axis, row["floor_trims_mm"])
    ):
        raise ValueError("source does not match imported floor")
    if query.get("staged"):
        observation = {
            "status": report["status"],
            "islands": feature["islands"],
            "side": side,
            "floor_mm": float(floor),
        }
        if report["status"] == "pass":
            last = report["plan"][-1]
            return {
                **observation,
                "plan": report["plan"],
                "entries": len(report["suggested"]["access"]),
                "fraction": last["fraction"],
                "residual_mm2": last["residual_mm2"],
                "residual_mm3": last["residual_mm3"],
            }
        # A verified failure with unrestricted holders has nested footprints.
        # Use the smallest qualifying cutter, or the smallest disconnected
        # one if every measured sweep needs multiple entries.
        eligible = [s["tool_index"] for s in report["stages"]] or [
            i for i, t in enumerate(feature["trials"]) if t[side]["status"] == "pass"
        ]
        index = min(eligible, key=lambda i: query["tools"][i]["cutter_radius_mm"])
        route = feature["trials"][index][side]
        c = route["coverage"]
        observation.update(
            tool_index=index,
            entries=c["center_components"],
            fraction=c["fraction"],
            residual_mm2=c["unreachable_mm2"],
            residual_mm3=c["unreachable_mm2"] * route["depth_mm"],
        )
        return _missed(observation, c, frame, shape, axis, floor, loops)
    route = feature["trials"][0][side]
    if route["status"] != report["status"] or not route.get("centerline_clear"):
        raise ValueError("not a measured floor defect")
    c = route["coverage"]
    if not (
        0 < c["fraction"] <= 1
        and type(c["center_components"]) is int
        and c["center_components"] >= 1
        and math.isclose(
            c["reachable_mm2"] + c["unreachable_mm2"], area, rel_tol=1e-8, abs_tol=1e-8
        )
        and math.isclose(
            c["fraction"], c["reachable_mm2"] / area, rel_tol=1e-8, abs_tol=1e-9
        )
        and (route["status"] == "pass")
        == (
            c["fraction"] >= query["minimum_floor_fraction"]
            and (not query.get("single_entry") or c["center_components"] == 1)
        )
        and c["holder_limited"] is False
        and c["clearance_radius_mm"] == query["tools"][0]["cutter_radius_mm"]
        and c["unreachable_mm2"] >= 0
    ):
        raise ValueError("unresolved pocket access")
    observation = {
        "status": report["status"],
        "fraction": c["fraction"],
        "entries": c["center_components"],
        "islands": feature["islands"],
        "side": side,
        "floor_mm": float(floor),
        "residual_mm2": c["unreachable_mm2"],
    }
    if route["status"] == "fail":
        return _missed(observation, c, frame, shape, axis, floor, loops)
    return observation


def _missed(observation, c, frame, shape, axis, floor, loops):
    point = c["missed_point_mm"]
    gap = c["missed_distance_mm"]
    uv = frame[:, :2].T @ (np.asarray(point) - shape[1:4])
    if not (
        0 < gap < math.inf
        and abs(point[axis] - floor) <= 1e-6
        and min(edge.distance(uv) for loop in loops for edge in loop) <= 1e-6
    ):
        raise ValueError("invalid missed boundary")
    return {
        **observation,
        "missed_point_mm": point,
        "missed_distance_mm": gap,
        "missed_uv": uv.tolist(),
    }


def run(previous, action, public, root, contract, confirm):
    privacy.check_payload(action)
    target = identifier(action["id"])
    source_index = next((i for i, s in enumerate(previous) if s["id"] == target), None)
    source = previous[source_index] if source_index is not None else None
    if (
        not source
        or source["op"] != "cut"
        or set(source) != {"id", "op", "shape"}
        or source["shape"][0] not in ("profile", "profile3d", "box")
    ):
        raise ValueError("expected an unconstrained, unrepeated polygonal cut")
    shape = source["shape"]
    if shape[0] != "box" and any(
        type(v) not in (int, float) for v in shape[sketch.header(shape) :]
    ):
        raise ValueError("cannot freeze parametric outline")
    query = discovery.contract(action["discover_access"])
    tree = query.get("cavity_tree", False)
    relief = action.get("holder_relief", False)
    if type(relief) is not bool or (
        relief and (not tree or not query.get("residual_map") or shape[0] == "box")
    ):
        raise ValueError("holder relief needs a mapped tree and polygon mouth")
    if tree and not relief and "maximum_remnant_mm3" not in query:
        raise ValueError("tree redesign needs a mapped remnant limit")
    stack = query.get("stepped", False)
    if stack and shape[0] != "box":
        raise ValueError("stepped relief requires a box mouth")
    if (
        len(query["tools"]) != 1 and not query.get("staged")
    ) or "minimum_floor_fraction" not in query:
        raise ValueError("need one cutter or a staged tool list and a floor threshold")
    policy = edits.policy(
        {
            "windows": action["change_windows"],
            "minimum_change_mm3": 1e-8,
            "mode": "remove" if stack or relief else "add" if tree else "either",
        }
    )
    joint = "rounding_windows" in action
    relocate = "relocate" in action
    split = False
    adaptive_windows = None
    if relocate:
        request = action["relocate"]
        if (
            not relief
            or not isinstance(request, dict)
            or set(request) - {"split", "adaptive"} != {"id", "windows"}
            or type(request.get("split", False)) is not bool
            or type(request.get("adaptive", False)) is not bool
        ):
            raise ValueError(
                "relocation requires separate holder relief and seat windows"
            )
        seat_id = identifier(request["id"])
        (seat,) = [s for s in previous if s["id"] == seat_id]
        if (
            set(seat) != {"id", "op", "shape"}
            or seat["op"] != "cut"
            or seat["shape"][0] != "box"
        ):
            raise ValueError("expected an unrepeated box seat")
        seat_policy = edits.policy(
            {"windows": request["windows"], "minimum_change_mm3": 1e-8}
        )
        split = request.get("split", False)
        if joint and not request.get("adaptive"):
            raise ValueError("rounding with relocation requires adaptive splitting")
        if request.get("adaptive"):
            adaptive_windows = policy["windows"], seat_policy["windows"]
            if not split or any(
                w[0] != "box" for group in adaptive_windows for w in group
            ):
                raise ValueError("adaptive relocation requires split and box windows")
        if split:
            split_policy = edits.policy(
                {
                    "windows": action["change_windows"] + request["windows"],
                    "minimum_change_mm3": 1e-8,
                }
            )
    if joint:
        if not relief or "maximum_remnant_mm3" not in query:
            raise ValueError(
                "coordinated repair requires holder relief and a remnant cap"
            )
        rounding = edits.policy(
            {
                "windows": action["rounding_windows"],
                "mode": "add",
                "minimum_change_mm3": 1e-8,
            }
        )
        combined = edits.policy(
            {
                "windows": action["change_windows"]
                + action["rounding_windows"]
                + (request["windows"] if relocate else []),
                "minimum_change_mm3": 1e-8,
            }
        )
    grid = repair.settings(public["parameters"])
    specs = [contract(action, values, public["bounds"]) for values in grid]
    if any(
        {r["expect"] for r in spec["spec"]["regions"]} != {"material", "void"}
        for spec in specs
    ):
        raise ValueError("protect material and void")
    originals = []
    # Each worker owns its settings until the corresponding pool joins.
    intermediates = {}

    def evaluate(item):
        index, details, program = item
        parent = details.get("relief_trial")
        move = details if "relocated" in details else None
        partial = details.get("partial", False)
        intermediate = joint and index and not partial and "round_mm" not in details
        folder = root / f"branch-{index}"
        folder.mkdir(mode=0o700)
        write(folder / "source.json", program)
        trial = {"index": index, **details, "status": "unverified", "settings": []}
        signatures = set()
        nominal = None
        try:
            for i, (values, spec) in enumerate(zip(grid, specs, strict=True)):
                trial["setting"] = i
                steps, sources = lower(program, values, require_all=True)
                pos = sources.index(source_index)
                case = {"id": f"setting-{i}", "steps": steps, "values": values, **spec}
                row = attempt(case, folder, 30, preview=True)
                if row["status"] != "pass":
                    if row["status"] == "fail":
                        trial.update(explore.failure(case, row))
                    return trial
                solid = confirm(case, row, folder)
                selection = explore.selection(case, row)
                if not i:
                    nominal = selection
                elif not explore.consistent(nominal, selection):
                    trial["selection_changed"] = True
                    return trial
                floor = _floor(case, row, pos, relief, intermediate)
                trial["settings"].append(floor)
                signatures.add(measurement_key(row["facts"]))
                if not index:
                    originals.append((solid, row, floor, selection))
                    continue
                if floor["status"] != "pass" and not (
                    intermediate
                    and floor.get("corners")
                    or partial
                    and floor.get("wall") == details["wall"]
                    and floor["defect"]["level"] == details["level"]
                ):
                    trial.update(status="fail", failed=["floor_access"])
                    return trial
                before, original, prior, original_selection = originals[i]
                # Re-imported planar tree floors can differ by a few ULPs.
                interface = "lower_levels" if stack else "islands"
                if (
                    not explore.consistent(original_selection, selection)
                    or floor["side"] != prior["side"]
                    or floor[interface] != prior[interface]
                    or not math.isclose(
                        floor["floor_mm"],
                        prior["floor_mm"],
                        rel_tol=0,
                        abs_tol=1e-9 if tree else 0,
                    )
                ):
                    raise ValueError("changed floor selection")
                if parent:
                    middle, midrow, prior_edit = intermediates[parent][i]
                    removed = prior_edit["removed_mm3"]
                if tree:
                    strip = _tree_unchanged(
                        (midrow if parent else original)["discovery"],
                        row["discovery"],
                        move,
                        public["bounds"],
                    )
                setting = folder / case["id"]
                if parent and move:
                    seat_folder = setting / "translation"
                    seat_folder.mkdir(mode=0o700)
                    translation = repair.difference(
                        middle, solid, midrow, row, seat_policy, seat_folder
                    )
                    if translation["status"] != "pass":
                        trial.update(
                            status=translation["status"], failed=["relocate.windows"]
                        )
                        return trial
                    floor["wall_removed_mm3"] = removed
                    floor["seat_removed_mm3"] = translation["removed"]["volume_mm3"]
                elif parent:
                    corner_folder = setting / "rounding"
                    corner_folder.mkdir(mode=0o700)
                    addition = repair.difference(
                        middle, solid, midrow, row, rounding, corner_folder
                    )
                    if addition["status"] != "pass":
                        trial.update(
                            status=addition["status"], failed=["rounding_windows"]
                        )
                        return trial
                    floor["rounding_added_mm3"] = addition["added"]["volume_mm3"]
                scope = seat_policy if move else policy
                if parent:
                    scope = split_policy if move else combined
                diff = repair.difference(
                    before,
                    solid,
                    original,
                    row,
                    scope,
                    setting,
                )
                floor.update(
                    added_mm3=diff["added"]["volume_mm3"],
                    removed_mm3=diff["removed"]["volume_mm3"],
                    outside_mm3=diff["outside_mm3"],
                )
                if diff["status"] != "pass":
                    trial.update(
                        status=diff["status"],
                        failed=[
                            "combined_windows"
                            if parent
                            else "relocate.windows"
                            if move
                            else "change_windows"
                        ],
                    )
                    return trial
                if parent and move:
                    # The two edits occupy different axial layers. Their
                    # measured contributions must survive without cancellation.
                    for side, expected in (
                        ("added", strip),
                        ("removed", strip + removed),
                    ):
                        if not math.isclose(
                            diff[side]["volume_mm3"],
                            expected,
                            rel_tol=1e-8,
                            abs_tol=1e-7,
                        ):
                            raise ValueError("inconsistent split relief")
                elif parent:
                    # Rounding can restore part of the removed strip. The same
                    # overlap must disappear from both direct difference terms.
                    restored = removed - floor["removed_mm3"]
                    seat_volume = prior_edit["added_mm3"]
                    covered = (
                        seat_volume + floor["rounding_added_mm3"] - floor["added_mm3"]
                    )
                    # Neither side of the lower translation can be cancelled
                    # by an addition confined to the mouth layer.
                    if min(
                        restored,
                        covered,
                        floor["removed_mm3"] - seat_volume,
                        floor["added_mm3"] - seat_volume,
                    ) < -1e-7 or not math.isclose(
                        restored, covered, rel_tol=1e-8, abs_tol=1e-7
                    ):
                        raise ValueError("inconsistent relief and rounding overlap")
                    floor["restored_mm3"] = max(0.0, restored)
                    if seat_volume:
                        floor["seat_removed_mm3"] = prior_edit.get(
                            "seat_removed_mm3", removed
                        )
                        floor["wall_removed_mm3"] = prior_edit.get(
                            "wall_removed_mm3", 0.0
                        )
                if move:
                    for side in ("added", "removed"):
                        part = (translation if parent else diff)[side]
                        if (
                            type(part["pieces"]) is not int
                            or part["pieces"] != 1
                            or not math.isclose(
                                part["volume_mm3"], strip, rel_tol=1e-8, abs_tol=1e-7
                            )
                        ):
                            raise ValueError("unexpected seat translation")
                elif relief and not parent:
                    pieces = diff["removed"]["pieces"]
                    expected = (
                        details["length_mm"]
                        * details["extension_mm"]
                        * floor["depth_mm"]
                    )
                    if (
                        type(pieces) is not int
                        or pieces != 1
                        or not math.isclose(
                            floor["removed_mm3"], expected, rel_tol=1e-8, abs_tol=1e-7
                        )
                    ):
                        raise ValueError("unexpected wall relief")
                elif tree:
                    gain = addition if parent else diff
                    pieces = gain["added"]["pieces"]
                    if type(pieces) is not int or pieces != len(details["corners"]):
                        raise ValueError("unexpected corner count")
                    expected = (
                        len(details["corners"])
                        * (1 - math.pi / 4)
                        * details["round_mm"] ** 2
                        * floor["depth_mm"]
                    )
                    if not math.isclose(
                        gain["added"]["volume_mm3"],
                        expected,
                        rel_tol=1e-8,
                        abs_tol=1e-7,
                    ):
                        raise ValueError("unexpected corner change")
                if intermediate or partial:
                    intermediates[index].append((solid, row, floor))
            if len(signatures) != len(grid):
                trial["indistinguishable_edits"] = True
                return trial
            del trial["setting"]
            trial["status"] = (
                "pass"
                if all(f["status"] == "pass" for f in trial["settings"])
                else "fail"
            )
            if index and trial["status"] == "pass":
                changes = [f["added_mm3"] + f["removed_mm3"] for f in trial["settings"]]
                trial["score"] = [max(changes), math.fsum(changes)]
        except (
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            ArithmeticError,
            OSError,
            subprocess.SubprocessError,
        ):
            return trial
        return trial

    baseline = evaluate((0, {}, previous))
    feedback = {
        "selected": 0,
        "status": baseline["status"],
        "settings": grid,
        "trials": [baseline],
    }
    if len(originals) != len(grid) or baseline["status"] != "fail":
        return previous, feedback
    failed = [f for _, _, f, _ in originals if f["status"] == "fail"]
    if relief:
        candidates = _relieve(shape, failed)
    elif tree:
        candidates = _round_mouth(shape, failed, query["tools"])
    elif stack:
        candidates = stepped.widen(shape, failed, query["tools"])
    else:
        defect = max(
            failed,
            key=lambda f: (f["entries"], 1 - f["fraction"], f["missed_distance_mm"]),
        )
        radius = query["tools"][defect.get("tool_index", 0)]["cutter_radius_mm"]
        candidates = proposals(shape, radius, defect)
    jobs = []
    try:
        for details, candidate in candidates:
            program = repair.patch(previous, [{**source, "shape": candidate}])
            jobs.append((len(jobs) + 1, details, program))
    except (ValueError, ArithmeticError):
        feedback["generation_unverified"] = True
        return previous, feedback
    if not jobs:
        feedback["no_proposal"] = True
        return previous, feedback
    split_moves = {}
    if relocate:
        try:
            offsets = [d for _, d, _ in jobs]
            level, direction, sign, wall_limit, seat_limit = _seat_binding(
                previous,
                seat,
                source_index,
                originals,
                grid,
                public["bounds"],
                offsets[0]["wall"],
                adaptive_windows,
            )
            total = offsets[0]["extension_mm"]
            shares = []
            if adaptive_windows:
                shares = _allocations(total, wall_limit, seat_limit)
                feedback["allocation"] = {
                    "target_mm": total,
                    "wall_limit_mm": wall_limit,
                    "seat_limit_mm": seat_limit,
                    "extensions_mm": shares,
                }
            elif split:
                shares = [round(total * share / 8, 9) for share in (3, 4, 5)]
            partials = list(_relieve(shape, failed, offsets=shares))
            remaining = [
                {
                    **d,
                    "extension_mm": round(total - d["extension_mm"], 9),
                }
                for d, _ in partials
            ]
            moves = list(
                _seat_moves(
                    previous,
                    seat,
                    level,
                    direction,
                    sign,
                    offsets + remaining,
                )
            )
            for details, program in moves[: len(offsets)]:
                jobs.append((len(jobs) + 1, details, program))
            for (details, candidate), move_job in zip(
                partials, moves[len(offsets) :], strict=True
            ):
                index = len(jobs) + 1
                split_moves[index] = move_job
                jobs.append(
                    (
                        index,
                        {**details, "partial": True, "level": move_job[0]["level"]},
                        repair.patch(previous, [{**source, "shape": candidate}]),
                    )
                )
        except (ValueError, KeyError, IndexError, TypeError, ArithmeticError):
            feedback["relocation_unverified"] = True
    intermediates.update({j: [] for j, _, _ in jobs})
    with ThreadPoolExecutor(max_workers=min(3, len(jobs))) as pool:
        trials = list(pool.map(evaluate, jobs))
    if split_moves:
        followups = []
        for parent, (details, moved) in split_moves.items():
            trial = trials[parent - 1]
            if trial["status"] != "fail" or len(intermediates[parent]) != len(grid):
                continue
            trial["failed"] = ["floor_access"]
            program = repair.patch(moved, [jobs[parent - 1][2][source_index]])
            followups.append(
                (
                    len(jobs) + len(followups) + 1,
                    {
                        **details,
                        "relief_trial": parent,
                        "extension_mm": trial["extension_mm"],
                    },
                    program,
                )
            )
        intermediates.update({j: [] for j, _, _ in followups})
        with ThreadPoolExecutor(max_workers=3) as pool:
            trials.extend(pool.map(evaluate, followups))
        jobs.extend(followups)
    if joint:
        followups = []
        for trial, (_, _, widened) in zip(trials, jobs, strict=True):
            parent = trial["index"]
            if trial.get("partial"):
                continue
            if trial["status"] != "fail" or len(intermediates[parent]) != len(grid):
                continue
            failed = [f for f in trial["settings"] if f["status"] == "fail"]
            trial["failed"] = ["floor_access"]
            for details, candidate in _round_mouth(
                widened[source_index]["shape"], failed, query["tools"]
            ):
                program = repair.patch(widened, [{**source, "shape": candidate}])
                followups.append(
                    (
                        len(jobs) + len(followups) + 1,
                        {**details, "relief_trial": parent},
                        program,
                    )
                )
        if followups:
            with ThreadPoolExecutor(max_workers=3) as pool:
                trials.extend(pool.map(evaluate, followups))
            jobs.extend(followups)
    feedback["trials"].extend(trials)
    passing = [t for t in trials if t["status"] == "pass"]
    if not passing:
        return previous, feedback
    chosen = min(passing, key=lambda t: t["score"])["index"]
    feedback.update(status="pass", selected=chosen)
    return jobs[chosen - 1][2], feedback
