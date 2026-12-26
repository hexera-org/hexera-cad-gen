"""One quarantined correction per family, never substituted for reviewed CAD."""

import math
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import attachment, critic, fit, slices, thread

from .vehicle_checks import require


def plan(dims, process):
    measured = process["measurements"]
    require(
        process["formed_straight_insertion"] == "blocked"
        and min(measured["formed_mm3"]) > 1e-4
        and process["whole_drive_half_degree"] == "blocked",
        "no confirmed defects",
    )
    require(
        dims["wire"] == 0.8 and dims["pin"] in (5, 8) and dims["drill"] == 0.06,
        "unsupported revision",
    )
    # Preserve the 25 um allowance and at least 10 um radial running fit.
    options = [round(dims["drill"] - x / 1000, 6) for x in (25, 20, 10, 0)]
    gap = min(g for g in options if round(g - 0.025, 6) >= 0.01)
    return {
        **process["request"],
        "center_mm": measured["wire"]["center"],
        "stem_radius_mm": round(measured["cross"]["diameter"] / 2 - gap, 6),
        "head_mm": dims["head"],
        "cap_mm": dims["cap"],
        "hub_mm": dims["hub"],
        "tail_mm": dims["tail"],
    }


def assess(report, request, shaft):
    require(
        math.dist(report["center_mm"], request["center_mm"]) < 1e-5
        and abs(report["stem_mm"] / 2 - request["stem_radius_mm"]) < 1e-6,
        "wrong revision",
    )
    changes = {"clip", "pin", "keeper"}
    pairs = {
        ":".join(p)
        for p in combinations(sorted(set(request["signatures"]) | {"clip"}), 2)
        if set(p) & changes
    }
    require(
        set(report["modified_pairs"]) == pairs,
        "missing changed pair",
    )
    require(
        set(report["corridors"])
        == {"head", "pin", "rod", "rod_head", "clip_envelope_excluding_rod"}
        and "pin" in report["corridors"]["rod"]
        and "pin" in report["corridors"]["clip_envelope_excluding_rod"]
        and all(report["corridors"].values()),
        "missing insertion check",
    )
    failed = []
    for name, measure in report["modified_pairs"].items():
        if "box_lower_mm" in measure:
            require(measure["box_lower_mm"] > 1e-6, "unresolved exclusion")
        elif fit.verdict(measure, 0) != "clear":
            failed.append(name)
    for name, measures in report["corridors"].items():
        if any(fit.verdict(m, 0) != "clear" for m in measures.values()):
            failed.append(name)
    if (
        min(
            report["rod_stops_mm3"]
            + report["walk_stops_mm3"]
            + [report["clip_rigid_exit_mm3"]]
        )
        <= 1e-4
    ):
        failed.append("retention")
    gap = round(report["shaft_gap_mm"], 8)
    require(
        0.035 <= gap <= 0.06
        and len(report["rod_stops_mm3"]) == len(report["walk_stops_mm3"]) == 2,
        "missing retention or fit evidence",
    )
    for a, row in zip((-1, -0.3, -0.25, 0, 0.25, 0.3, 1), report["twist"], strict=True):
        require(
            a == row["angle_deg"]
            and row["overlap_mm3"] >= 0
            and (a != 0 or row["overlap_mm3"] == 0)
            and (abs(a) < 1 or row["overlap_mm3"] > 1e-4),
            "invalid rotation bracket",
        )
    # Conservative chord bound on a fixed-pin shaft; no flange compliance credit.
    lower = 4 * math.degrees(math.asin((gap - 1e-5) / shaft))
    if lower >= 0.5:
        failed.append("input free arc exceeds entire budget")
    worst = 4 * math.degrees(math.asin((gap + 0.025 - 1e-5) / shaft))
    if worst >= 0.5:
        failed.append("loose fit input free arc exceeds entire budget")
    return {
        "geometry_failures": failed,
        "fixed_pin_free_arc_lower_deg": lower,
        "loose_fit_free_arc_lower_deg": worst,
        "before_fixed_pin_free_arc_lower_deg": 4
        * math.degrees(math.asin((0.06 - 1e-5) / shaft)),
        "radial_clearance_range_mm": [gap - 0.025, gap + 0.025],
        "unqualified": [
            "clip expansion, fatigue and removal tooling",
            "keeper groove strength",
            "whole-drive backlash and tolerance stack",
            "nonstandard pin and keeper; separate qualification required",
        ],
    }


def regenerate(folder, dims, nominal):
    process = nominal["process"]
    req = plan(dims, process)
    raw = critic._artifact(folder, "assembly.step", 32 * 1024**2)
    require(
        attachment.digest(raw)
        == req["sha256"]
        == nominal["evidence"]["request"]["sha256"],
        "changed revision baseline",
    )
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "assembly.step").write_bytes(raw)
        built = thread._worker(work, "cad.service_worker", req, "candidate.json")
        candidate = critic._artifact(work, "candidate.step", 32 * 1024**2)
        require(
            attachment.digest(candidate) == built["sha256"] != req["sha256"],
            "changed candidate",
        )
        before = req["signatures"]
        after = built["signatures"]
        require(
            set(after) == set(before) | {"clip"}
            and all(
                math.dist(before[k][:4], after[k][:4]) < 1e-3
                for k in set(before) - {"pin", "keeper"}
            ),
            "protected component changed",
        )
        # Force the second worker to match every protected body to the ORIGINAL.
        expected = {**before, **{k: after[k] for k in ("pin", "keeper", "clip")}}
        check = {
            "sha256": built["sha256"],
            "signatures": expected,
            "head_mm": dims["head"],
            "hub_mm": dims["hub"],
        }
        report = thread._worker(
            work, "cad.service_check_worker", check, "inspection.json"
        )
        (work / "assembly.step").write_bytes(candidate)
        x, z = req["center_mm"]
        scene = {
            **check,
            "section": {
                "axis": "x",
                "focus": [x, 0, z + 2],
                "width": 17,
                "keys": ["pin", "keeper", "clip"],
            },
        }
        section = thread._worker(work, "cad.assembly_scene_worker", scene, "scene.json")
        rgb = critic._artifact(work, "section.rgb", slices.SIDE**2 * 3)
        image = slices.png(
            np.frombuffer(rgb, np.uint8).reshape(slices.SIDE, slices.SIDE, 3)
        )
    verdict = assess(report, req, dims["shaft"])
    dest = folder / "Concept"
    dest.mkdir(mode=0o700)
    (dest / "candidate.step").write_bytes(candidate)
    (dest / "keeper.png").write_bytes(image)
    meta = {
        "schema": "hexera/service-concept/1",
        "release": "HOLD",
        "manufacturing_qualified": False,
        "promoted": False,
        "sha256": built["sha256"],
        "units": "mm",
        "source_sha256": req["sha256"],
        "request": req,
        "reinspection_request": check,
        "reinspection": report,
        "section": {
            **section,
            "spec": scene["section"],
            "sha256": attachment.digest(image),
        },
        "assessment": verdict,
        "change": "Closer stem, straight headed keeper and removable slotted clip. Concept only; do not substitute into baseline BOM.",
    }
    (dest / "candidate.step.json").write_bytes(attachment.encode(meta))
    return {
        "sha256": built["sha256"],
        "before_radial_mm": dims["drill"],
        "after_radial_mm": report["shaft_gap_mm"],
        **verdict,
    }
