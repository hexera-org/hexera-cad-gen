"""Bounded, public pocket redesign. Source proposals never substitute for STEP checks."""

import math
import subprocess
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations, product

import numpy as np

from .. import arcs, privacy, sketch
from ..cases import measurement_key
from ..program import identifier
from ..run import attempt, write
from . import discovery, edits, explore, reach, repair, stepped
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


def _floor(case, row, source_index):
    """Bind the sole measured floor to the edited cut at this setting."""
    query = case["discover_access"]
    report = discovery.feedback(
        row["discovery"],
        query["tools"],
        case["spec"]["bounds"],
        case["steps"],
        query=query,
        facts=row["facts"],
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
    if query.get("cavity_tree"):
        raise ValueError("compare complete cavity trees with explore")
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
            "mode": "remove" if stack else "either",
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

    def evaluate(item):
        index, details, program = item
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
                floor = _floor(case, row, pos)
                trial["settings"].append(floor)
                signatures.add(measurement_key(row["facts"]))
                if not index:
                    originals.append((solid, row, floor, selection))
                    continue
                if floor["status"] != "pass":
                    trial.update(status="fail", failed=["floor_access"])
                    return trial
                before, original, prior, original_selection = originals[i]
                if not explore.consistent(original_selection, selection) or any(
                    floor[k] != prior[k]
                    for k in (
                        "side",
                        "floor_mm",
                        "lower_levels" if stack else "islands",
                    )
                ):
                    raise ValueError("changed floor selection")
                diff = repair.difference(
                    before, solid, original, row, policy, folder / case["id"]
                )
                floor.update(
                    added_mm3=diff["added"]["volume_mm3"],
                    removed_mm3=diff["removed"]["volume_mm3"],
                    outside_mm3=diff["outside_mm3"],
                )
                if diff["status"] != "pass":
                    trial.update(status=diff["status"], failed=["change_windows"])
                    return trial
            if len(signatures) != len(grid):
                trial["indistinguishable_edits"] = True
                return trial
            del trial["setting"]
            trial["status"] = (
                "pass"
                if all(f["status"] == "pass" for f in trial["settings"])
                else "fail"
            )
            if index:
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
    if stack:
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
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        trials = list(pool.map(evaluate, jobs))
    feedback["trials"].extend(trials)
    passing = [t for t in trials if t["status"] == "pass"]
    if not passing:
        return previous, feedback
    chosen = min(passing, key=lambda t: t["score"])["index"]
    feedback.update(status="pass", selected=chosen)
    return jobs[chosen - 1][2], feedback
