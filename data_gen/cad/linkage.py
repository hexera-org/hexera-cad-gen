"""Bind a planar loop to measured journals, then verify its complete stroke."""

import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from ..isolation import ENV, kernel
from ..strict import key, loads
from . import attachment, critic, fourbar, insertion, journal, placement


def measured_axes(walls, pivots):
    axes = []
    measurements = []
    seen = set()
    for pivot in pivots:
        shaft = pivot["shaft"]
        center = None
        for bore, z, overlap in pivot["bearings"]:
            rule = {
                "shaft": shaft,
                "bearing": bore,
                "axis": "z",
                "station_mm": [*pivot["xy_mm"], z],
                "datum_tolerance_mm": 0.001,
                "minimum_engagement_mm": overlap,
                "radial_gap_mm": pivot["radial_gap_mm"],
                **dict.fromkeys(journal.ERRORS, 0),
            }
            report = journal.assess(rule, walls[shaft], walls[bore])
            if report["status"] != "pass":
                raise ValueError(f"{shaft}/{bore}: journal {report['status']}")
            wall = key([bore, report["bore"]])
            if wall in seen:
                raise ValueError("duplicate joint land")
            seen.add(wall)
            if center is None:
                center = report["shaft"]["rims_mm"][0][:2]
            for side in ("shaft", "bore"):
                if (
                    max(math.dist(p[:2], center) for p in report[side]["rims_mm"])
                    > fourbar.EPS
                ):
                    raise ValueError("eccentric linkage journal")
            measurements.append(report)
        axes.append(center)
    return axes, measurements


def verify(request, evidence):
    if evidence["request_id"] != key(request):
        raise ValueError("unbound four-bar sweep")
    minimum = request["minimum_mm"]
    paths = fourbar.paths(
        request["metrics"], request["groups"], request["boxes"], minimum
    )
    results = []
    for (pair, gap, bound), samples in zip(paths, evidence["samples"], strict=True):
        if gap is not None:
            if samples != []:
                raise ValueError("unexpected sweep evidence")
            row = {
                "method": "z_separation",
                "lower_bound_mm": gap,
                "poses": 0,
                "status": "clear",
            }
        else:
            row = insertion.verify(samples, bound, minimum)
            if row["status"] != "clear":
                raise ValueError(f"{pair}: four-bar sweep {row['status']}")
            row.update(method="coupled_sweep", **bound)
        results.append({"parts": pair, **row})
    return results


def sweep(solids, rows, metrics, motion):
    request = {
        "hashes": {k: attachment.digest(v) for k, v in solids.items()},
        "metrics": metrics,
        "groups": motion["groups"],
        "boxes": {k: r["bounds"] for k, r in rows.items()},
        "minimum_mm": motion["minimum_mm"],
    }
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for i, name in enumerate(sorted(solids)):
            (folder / f"member{i}.step").write_bytes(solids[name])
        subprocess.run(
            kernel(folder, "cad.fourbar_worker", attachment.encode(request).decode()),
            check=True,
            env=ENV,
            timeout=110,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        evidence = loads(critic._artifact(folder, "paths.json", 32 * 1024**2))
    return verify(request, evidence), evidence


def check(work, report, frames, motion):
    from .product import assemble

    output = motion["output"]
    name = output["part"]
    members = report["members"]
    source = {n: critic._artifact(work, f"{n}/model.step") for n in members}
    vertices = attachment.extract(source[name])[1]["brep"]["vertices_mm"]
    if sum(math.dist(v, output["vertex_mm"]) <= fourbar.EPS for v in vertices) != 1:
        raise ValueError("missing or ambiguous rocker vertex")
    solids = source.copy()
    rows = members.copy()
    placements = {}
    for n, frame in frames.items():
        solids[n], data = placement.install(source[n], [frame])
        rows[n] = {**data["facts"], "step_sha256": data["step_sha256"]}
        placements[n] = data
    report["frames"] = frames
    neutral = placement.point(
        output["vertex_mm"], [frames[name]] if name in frames else []
    )
    assembly = assemble(
        work, rows, solids=solids, output=(name, neutral), journals=True
    )
    assembly["placements"] = placements
    report["assembly"] = assembly
    pivots = motion["pivots"] + motion["drive_pins"]
    centers, journals = measured_axes(assembly["walls"], pivots)
    axes = centers[:4]
    for i, anchor in enumerate(centers[4:]):
        if min(math.dist(anchor, p) for p in centers[: 4 + i]) < fourbar.EPS:
            raise ValueError("drive pin requires an independent axis")
    metrics = fourbar.analyze(
        axes, motion["limits_deg"], motion["minimum_transmission_deg"]
    )
    if not all(
        output["minimum_deg"] <= abs(a) <= output["maximum_deg"]
        for a in metrics["output_deg"]
    ):
        raise ValueError("derived output outside limits")
    center = complex(*axes[3])
    lever = complex(*assembly["vertex_mm"][:2]) - center
    if abs(lever) < 1:
        raise ValueError("insufficient measurement lever")
    paths, evidence = sweep(solids, rows, metrics, motion)
    stops = []
    extra = []
    angles = []
    for index, theta in enumerate(metrics["limits_rad"]):
        pose = fourbar.solve(metrics, theta)
        end_rows = rows.copy()
        end_solids = solids.copy()
        for group, names in motion["groups"].items():
            if group == "ground":
                continue
            x, y, angle = fourbar.transform(metrics, group, pose)
            change = {
                "angle_deg": math.degrees(angle),
                "axis": [0, 0, 1],
                "pivot_mm": [0, 0, 0],
                "offset_mm": [x, y, 0],
            }
            for n in names:
                transforms = ([frames[n]] if n in frames else []) + [change]
                end_solids[n], data = placement.install(source[n], transforms)
                end_rows[n] = {**data["facts"], "step_sha256": data["step_sha256"]}
                if n == name:
                    target = placement.point(output["vertex_mm"], transforms)
        filename = f"limit-{index}.step"
        stop = assemble(
            work,
            end_rows,
            solids=end_solids,
            filename=filename,
            output=(name, target),
            journals=True,
        )
        expected = []
        for pivot, xy in zip(pivots, centers, strict=True):
            (group,) = [
                g for g, names in motion["groups"].items() if pivot["shaft"] in names
            ]
            tx, ty, rotation = fourbar.transform(metrics, group, pose)
            pt = insertion.rotate_point(
                [*xy, 0],
                {
                    "axis": [0, 0, 1],
                    "pivot_mm": [0, 0, 0],
                    "angle_deg": math.degrees(rotation),
                },
            )
            expected.append({**pivot, "xy_mm": [pt[0] + tx, pt[1] + ty]})
        observed, lands = measured_axes(stop["walls"], expected)
        if any(
            math.dist(o, e["xy_mm"]) > fourbar.EPS
            for o, e in zip(observed, expected, strict=True)
        ):
            raise ValueError("stop pivot position mismatch")
        stop["axes_mm"] = observed
        stop["journals"] = lands
        delta = (complex(*stop["vertex_mm"][:2]) - center) / lever
        angle = math.degrees(math.atan2(delta.imag, delta.real))
        if (
            abs(angle - metrics["output_deg"][index]) > 1e-5
            or abs(abs(delta) - 1) > 1e-5
        ):
            raise ValueError("incorrect measured output")
        angles.append(angle)
        gaps = {tuple(sorted(p["parts"])): p["distance_mm"] for p in stop["pairs"]}
        for row, samples in zip(paths, evidence["samples"], strict=True):
            gap = gaps[tuple(row["parts"])]
            if gap < motion["minimum_mm"] or (
                samples
                and abs(gap - samples[index]["measurement"]["distance_mm"])
                > insertion.GUARD_MM
            ):
                raise ValueError("exported four-bar stop disagrees with sweep")
        stops.append(stop)
        extra.append(filename)
    raw = attachment.encode(evidence)
    (work / "paths.json").write_bytes(raw)
    report["motion"] = {
        "contract": motion,
        "metrics": metrics,
        "limits": stops,
        "journals": journals,
        "paths": paths,
        "paths_sha256": attachment.digest(raw),
        "summary": {
            "paths": len(paths),
            "poses": sum(p["poses"] for p in paths),
            "lower_bound_mm": min(p["lower_bound_mm"] for p in paths),
            "journals": len(journals),
            "output_deg": angles,
        },
    }
    return [*extra, "paths.json"]
