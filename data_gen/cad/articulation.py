"""A single driven rigid group in a product, with optional pin/bore contracts."""

import math
from itertools import product as cartesian

from ..program import identifier
from ..strict import key
from . import attachment, critic, fit, insertion, journal, language, placement


def contract(item, parts, env):
    if isinstance(item, dict) and item.get("kind") == "fourbar":
        from . import fourbar

        return fourbar.contract(item, parts, env)
    if not isinstance(item, dict) or item.get("kind") not in ("revolute", "prismatic"):
        raise ValueError("unsupported motion")
    rotating = item["kind"] == "revolute"
    fields = {
        "kind",
        "moving",
        "minimum_mm",
        "axis",
        "limits_deg" if rotating else "limits_mm",
    }
    if rotating:
        fields.add("pivot_mm")
    if set(item) - {"journals", "output"} != fields:
        raise ValueError("invalid motion fields")
    moving = item["moving"]
    if (
        not isinstance(moving, list)
        or not 0 < len(moving) < len(parts)
        or any(identifier(k) not in parts for k in moving)
        or len(set(moving)) != len(moving)
        or len(moving) * (len(parts) - len(moving)) > 24
    ):
        raise ValueError("invalid moving group")

    def scalar(x):
        return language.scalar(x, env, set())

    minimum = scalar(item["minimum_mm"])
    axis = placement.vector(item["axis"], env)
    length = math.hypot(*axis)
    if minimum <= 0 or length < 1e-6:
        raise ValueError("invalid clearance or axis")
    axis = [x / length for x in axis]
    limits = item["limits_deg" if rotating else "limits_mm"]
    if not isinstance(limits, list) or len(limits) != 2:
        raise ValueError("invalid limits")
    lo, hi = map(scalar, limits)
    if (
        not lo <= 0 <= hi
        or hi - lo <= insertion.GUARD_MM
        or (rotating and hi - lo > 360)
    ):
        raise ValueError("limits must contain neutral and a nonzero stroke")
    pivot = placement.vector(item["pivot_mm"], env) if rotating else [0, 0, 0]
    plans = []
    for value in (lo, hi):
        if not value:
            continue
        if rotating:
            plans.append(
                insertion.rotation_contract(parts, (moving[0], pivot, axis, value))
            )
        else:
            plans.append(
                insertion.contract(parts, (moving[0], [value * x for x in axis]))
            )
    journals = []
    if "journals" in item:
        if (
            not isinstance(item["journals"], list)
            or not 1 <= len(item["journals"]) <= 8
        ):
            raise ValueError("expected one to eight journals")
        for spec in item["journals"]:
            if not isinstance(spec, dict) or not spec:
                raise ValueError("invalid journal")
            resolved = {
                k: v
                if k in ("axis", "shaft", "bearing")
                else [scalar(x) for x in v]
                if isinstance(v, list)
                else scalar(v)
                for k, v in spec.items()
            }
            journal.contract(parts, [resolved])
            i = "xyz".index(resolved["axis"])
            if resolved["shaft"] in moving or any(
                axis[j] != 0 for j in range(3) if j != i
            ):
                raise ValueError("journal requires a fixed shaft parallel to the drive")
            if (
                rotating
                and journal._distance(pivot, resolved["station_mm"], i) > journal.EPS
            ):
                raise ValueError("journal does not lie on rotation axis")
            journals.append(resolved)
        if not any(s["bearing"] in moving for s in journals):
            raise ValueError("no driven bearing")
    output = None
    if "output" in item:
        spec = item["output"]
        if (
            not isinstance(spec, dict)
            or set(spec)
            != {"part", "vertex_mm", "direction", "displacements_mm", "tolerance_mm"}
            or spec["part"] not in moving
        ):
            raise ValueError("invalid motion output")
        direction = placement.vector(spec["direction"], env)
        norm = math.hypot(*direction)
        targets = spec["displacements_mm"]
        tolerance = scalar(spec["tolerance_mm"])
        if (
            norm < 1e-6
            or not isinstance(targets, list)
            or len(targets) != len(plans)
            or tolerance < 1e-6
        ):
            raise ValueError("invalid output requirements")
        output = {
            "part": spec["part"],
            "vertex_mm": placement.vector(spec["vertex_mm"], env),
            "direction": [v / norm for v in direction],
            "displacements_mm": list(map(scalar, targets)),
            "tolerance_mm": tolerance,
        }
    return {
        "moving": moving,
        "output": output,
        "plans": plans,
        "minimum_mm": minimum,
        "journals": journals,
    }


def _engagement(solids, motion):
    seen = set()
    results = []
    for spec in motion["journals"]:
        a, b = spec["shaft"], spec["bearing"]
        item = spec.copy()
        if b in motion["moving"]:
            # A slide along the bearing axis does not change radial offset.
            # Bound both stroke extremes in addition to the specified float.
            stroke = max(math.hypot(*p.get("start_mm", [0])) for p in motion["plans"])
            item["axial_float_mm"] += stroke
        result = journal.check(solids[a], solids[b], [a, b], item)
        if result["status"] != "pass":
            raise ValueError(f"{a}/{b}: journal {result['status']}")
        if "start_deg" in motion["plans"][0]:
            i = "xyz".index(spec["axis"])
            for wall in (result["bore"], result["shaft"]):
                if any(
                    journal._distance(p, motion["plans"][0]["pivot_mm"], i)
                    > journal.EPS
                    for p in wall["rims_mm"]
                ):
                    raise ValueError("journal eccentric to pivot")
        identity = key([b, result["bore"]])
        if identity in seen:
            raise ValueError("reused bearing wall")
        seen.add(identity)
        results.append(result)
    return results


def _sweep(solids, rows, motion):
    moving = motion["moving"]
    minimum = motion["minimum_mm"]
    for a, b in cartesian(moving, [name for name in solids if name not in moving]):
        endpoint = fit.check_bytes(solids[a], solids[b], minimum)
        for i, plan in enumerate(motion["plans"]):
            # A simultaneous inverse rotation of both solids preserves their
            # separation. Move the smaller-radius one for a tighter bound.
            plan = {**plan, "part": a}
            index = 0
            if "start_deg" in plan:
                ra, rb = [
                    insertion.sweep_bound(plan, rows[n]["bounds"])["radius_bound_mm"]
                    for n in (a, b)
                ]
                if rb < ra:
                    index = 1
                    plan.update(part=b, start_deg=-plan["start_deg"])
            report, samples = insertion.check(
                solids[a],
                solids[b],
                index,
                plan,
                minimum,
                endpoint,
                bounds=rows[plan["part"]]["bounds"],
            )
            if report["status"] != "clear":
                raise ValueError(
                    f"{a}/{b}: sweep {report['status']} at {report.get('fraction', 'unresolved interval')}"
                )
            yield {
                "parts": [a, b],
                "limit_index": i,
                "relative_plan": plan,
                "result": report,
                "samples": samples,
            }


def _travel(output, neutral, limits):
    observed = []
    for expected, assembly in zip(output["displacements_mm"], limits, strict=True):
        delta = math.fsum(
            (b - a) * u
            for a, b, u in zip(
                neutral["vertex_mm"],
                assembly["vertex_mm"],
                output["direction"],
                strict=True,
            )
        )
        if not abs(delta - expected) <= output["tolerance_mm"]:
            raise ValueError("output displacement outside tolerance")
        observed.append(delta)
    return observed


def check(work, report, frames, motion):
    if motion and motion.get("kind") == "fourbar":
        from . import linkage

        return linkage.check(work, report, frames, motion)
    from .product import assemble

    members = report["members"]
    source = {k: critic._artifact(work, f"{k}/model.step") for k in members}
    output = motion and motion["output"]
    if output:
        vertices = attachment.extract(source[output["part"]])[1]["brep"]["vertices_mm"]
        if sum(math.dist(v, output["vertex_mm"]) <= 1e-6 for v in vertices) != 1:
            raise ValueError("missing or ambiguous local output vertex")
    extra = []

    def pose(filename, plan=None):
        rows = members.copy()
        solids = source.copy()
        placements = {}
        target = None
        for name in members:
            transforms = [frames[name]] if name in frames else []
            if plan and name in motion["moving"]:
                if "start_deg" in plan:
                    transforms.append(
                        {**insertion.rotation_pose(plan, 0), "offset_mm": [0, 0, 0]}
                    )
                else:
                    transforms.append(
                        {
                            "offset_mm": plan["start_mm"],
                            "angle_deg": 0,
                            "pivot_mm": [0, 0, 0],
                            "axis": [0, 0, 1],
                        }
                    )
            if output and name == output["part"]:
                target = (name, placement.point(output["vertex_mm"], transforms))
            if transforms:
                solids[name], data = placement.install(source[name], transforms)
                placements[name] = data
                rows[name] = {**data["facts"], "step_sha256": data["step_sha256"]}
        assembly = assemble(work, rows, solids=solids, filename=filename, output=target)
        assembly["placements"] = placements
        return assembly, solids, rows

    report["frames"] = frames
    report["assembly"], solids, rows = pose("assembly.step")
    if not motion:
        return extra
    journals = _engagement(solids, motion)
    paths = list(_sweep(solids, rows, motion))
    limits = []
    for i, plan in enumerate(motion["plans"]):
        filename = f"limit-{i}.step"
        assembly, _, _ = pose(filename, plan)
        for pair in assembly["pairs"]:
            if len(set(pair["parts"]) & set(motion["moving"])) == 1:
                (path,) = [
                    p
                    for p in paths
                    if p["limit_index"] == i and set(p["parts"]) == set(pair["parts"])
                ]
                sample = path["samples"][0]["measurement"]
                if (
                    pair["distance_mm"] < motion["minimum_mm"]
                    or abs(sample["distance_mm"] - pair["distance_mm"])
                    > insertion.GUARD_MM
                ):
                    raise ValueError("exported limit differs from verified path")
        limits.append(assembly)
        extra.append(filename)
    raw = attachment.encode(paths)
    if len(raw) > 32 * 1024**2:
        raise ValueError("motion evidence too large for replay")
    (work / "paths.json").write_bytes(raw)
    extra.append("paths.json")
    report["motion"] = {
        "contract": motion,
        "limits": limits,
        "journals": journals,
        "paths_sha256": attachment.digest(raw),
        "summary": {
            **(
                {"displacements_mm": _travel(output, report["assembly"], limits)}
                if output
                else {}
            ),
            "paths": len(paths),
            "poses": sum(p["result"]["poses"] for p in paths),
            "lower_bound_mm": min(p["result"]["lower_bound_mm"] for p in paths),
            "journals": len(journals),
        },
    }
    return extra
