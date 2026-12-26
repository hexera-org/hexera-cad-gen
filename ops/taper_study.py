"""Development-only seating experiment after a size-only fit contradiction."""

from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import attachment, critic, slices, thread
from data_gen.strict import key

from . import assembly_vision as av
from .production_metadata import write
from .strength_study import read
from .vehicle_checks import require


def plan(d, nominal, parts, challenge):
    require(
        not challenge["size_only_feasible"]
        and nominal["process"]["whole_drive_half_degree"] == "blocked",
        "no authorized design study",
    )
    cross = nominal["process"]["measurements"]["cross"]
    return {
        "sources": {name: parts[name]["sha256"] for name in ("shaft", "hub")},
        "z_mm": cross["center"][1],
        "half_length_mm": d["hub"] / 2 + 1.5,
        "slope": 0.025,
        "small_radius_mm": cross["diameter"] / 2 + 0.03,
    }


def reinspection(req, built):
    return {
        **{k: v for k, v in req.items() if k != "sources"},
        **{k: built[k] for k in ("sha256", "signatures")},
    }


def assess(report, req):
    require(set(report["interfaces"]) == {"shaft", "hub"}, "missing taper interface")
    for row in report["interfaces"].values():
        require(
            [x["dx_mm"] for x in row["axial_poses"]]
            == [-40, -20, -10, -4, -2, -1, -0.25, 0.25]
            and [x["angle_deg"] for x in row["twist"]] == [-0.25, -0.05, 0.05, 0.25]
            and [x["dy_mm"] for x in row["offsets"]] == [-0.025, 0.025],
            "missing taper samples",
        )
    items = list(report["interfaces"].values())
    return {
        "nominal_seat_no_overlap": all(r["seated_mm3"] < 1e-6 for r in items),
        "approach_samples_clear": all(
            x["overlap_mm3"] < 1e-6 for r in items for x in r["axial_poses"][:-1]
        ),
        "overtravel_stops": all(
            r["axial_poses"][-1]["overlap_mm3"] > 1e-5 for r in items
        ),
        "both_interfaces_stop_at_005_deg": all(
            x["witness"]["inside_both"] and x["overlap_mm3"] > 1e-5
            for r in items
            for x in r["twist"]
            if abs(x["angle_deg"]) == 0.05
        ),
        "boolean_disagreements": [
            {"interface": name, "angle_deg": x["angle_deg"]}
            for name, row in report["interfaces"].items()
            for x in row["twist"]
            if x["witness"]["inside_both"] and x["overlap_mm3"] <= 1e-5
        ],
        "misalignment_interference": any(
            x["overlap_mm3"] > 1e-5 for r in items for x in r["offsets"]
        ),
        "minimum_unseat_travel_for_running_fit_mm": (0.025 + 0.010) / req["slope"],
        "blocked": [
            "zero clearance at theoretical seat; running fit requirement not met",
            "retainer and extraction mechanism absent",
            "line reaming and remaining wall not qualified",
            "preload, contact stress, wear and loaded reversal unknown",
        ],
        "release": "HOLD",
    }


def run(folder, d, nominal, parts, challenge):
    req = plan(d, nominal, parts, challenge)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in req["sources"]:
            (work / (name + ".step")).write_bytes(
                critic._artifact(folder, name + ".step")
            )
        built = thread._worker(work, "cad.taper_worker", req, "taper.json")
        raw = critic._artifact(work, "taper.step")
    check = reinspection(req, built)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "taper.step").write_bytes(raw)
        reviewed = thread._worker(work, "cad.taper_worker", check, "taper.json")
        (work / "assembly.step").write_bytes(raw)
        spec = {
            "axis": "z",
            "focus": [0, 0, req["z_mm"]],
            "width": 2 * req["half_length_mm"] + 2,
            "keys": ["shaft", "pin", "hub"],
        }
        view = av.scene(work, {**check, "section": spec})
        png = slices.png(
            np.fromfile(work / "section.rgb", dtype=np.uint8).reshape(192, 192, 3)
        )
    dest = folder / "Concept"
    (dest / "taper.step").write_bytes(raw)
    (dest / "taper.png").write_bytes(png)
    meta = {
        "scope": "Three-body taper seating coupon only; not a replacement assembly. No retention.",
        "request": req,
        "build": built,
        "reinspection": reviewed,
        "assessment": assess(reviewed, req),
        "section": {**view, "spec": spec, "sha256": attachment.digest(png)},
        "release": "HOLD",
        "promoted": False,
        "manufacturing_qualified": False,
        "sha256": built["sha256"],
    }
    write(dest / "taper.step.json", meta)
    return verify(folder, req)


def verify(folder, req):
    dest = folder / "Concept"
    meta = read(dest, "taper.step.json")
    check = reinspection(req, meta["build"])
    report = meta["reinspection"]
    require(
        meta["request"] == req
        and meta["build"]["request_id"] == key(req)
        and report["request_id"] == key(check)
        and meta["section"]["request_id"]
        == key({**check, "section": meta["section"]["spec"]})
        and check["sha256"]
        == meta["sha256"]
        == attachment.digest(critic._artifact(dest, "taper.step"))
        and meta["section"]["sha256"]
        == attachment.digest(critic._artifact(dest, "taper.png"))
        and meta["assessment"] == assess(report, req)
        and meta["release"] == "HOLD"
        and meta["promoted"] is False
        and meta["manufacturing_qualified"] is False,
        "stale taper evidence",
    )
    return meta["assessment"]
