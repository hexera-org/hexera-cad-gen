"""Counter-witnesses before and after the authorized pin/keeper change."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, critic, thread
from data_gen.strict import key

from .production_metadata import write
from .strength_study import read
from .vehicle_checks import require


def clip_screen(groove):
    # Geometry of the generated 0.46 mm slot; a two-cantilever analogy only.
    opening = groove - 0.46
    require(0 < opening < 0.2, "outside clip screen")
    wall = 0.64 - 0.30
    trials = []
    for length in (1.0, 1.25, 1.5):
        strain = 1.5 * wall * (opening / 2) / length**2
        trials.append(
            {
                "assumed_arm_mm": length,
                "estimated_outer_fiber_strain": strain,
                "elastic_stress_demand_mpa": 200000 * strain,
            }
        )
    return {
        "slot_mm": 0.46,
        "minimum_spread_mm": opening,
        "trials": trials,
        "scope": "Straight cantilever surrogate, prescribed tip displacement. Not a curved spring solution, yield or fatigue rating.",
        "installation": "unqualified",
        "removal": "unqualified",
    }


def challenge(shaft, report, old, new):
    def arc(rows):
        require(len(rows) == 2, "missing rotation sign")
        for item in rows:
            lo, hi = item["clear_to_threshold"], item["blocked"]
            require(
                0 < hi - lo <= 0.001
                and len(item["samples"]) == 12
                and max(x for x, v in item["samples"] if v <= 1e-6) == lo
                and min(x for x, v in item["samples"] if v > 1e-6) == hi,
                "unstable angular bracket",
            )
        return [sum(row[k] for row in rows) for k in ("clear_to_threshold", "blocked")]

    rotation = {
        name: {k: arc(record[k]) for k in ("input", "barrel")}
        for name, record in [("baseline", old), ("concept", new)]
    }
    require(len(old["rod_alone"]) == 2 and not new["rod_alone"], "bad removal protocol")
    peak = max(row["overlap_mm3"] for row in new["withdrawal"])
    require(
        peak > 1e-4
        and new["withdrawal"][-1]["overlap_mm3"] <= 1e-6
        and new["clip_exit"]["blocked"] < 0.38,
        "unresolved removal",
    )
    # Determine whether a different size-only choice could possibly fit both
    # existing limits. Do not promote a tighter process or remove reserve.
    largest = shaft * math.sin(math.radians(0.5) / 4) + 1e-5 - 0.025
    minimum = 0.01 + 0.025
    return {
        "first_interference_brackets_deg": rotation,
        "threshold_mm3": 1e-6,
        "maximum_nominal_gap_from_loose_input_only_mm": largest,
        "minimum_nominal_gap_from_running_fit_mm": minimum,
        "size_only_feasible": largest >= minimum,
        "nominal_input_improved": rotation["concept"]["input"][1]
        < rotation["baseline"]["input"][0],
        "clip": clip_screen(report["clip_groove_diameter_mm"]),
        "peak_rigid_clip_interference_mm3": peak,
        "unclipped_sampled_rod_path_clear": all(
            r["overlap_mm3"] <= 1e-6 for r in new["unclipped_rod"]
        ),
        "unresolved": [
            "assembly tool access at all poses",
            "keeper cyclic retention",
            "spring yield and fatigue",
            "whole drive qualification",
        ],
        "release": "HOLD",
    }


def run(folder, nominal, shaft):
    meta = read(folder / "Concept", "candidate.step.json")
    records = []
    for path, source in [
        (folder / "assembly.step", nominal["process"]["request"]),
        (folder / "Concept/candidate.step", meta["reinspection_request"]),
    ]:
        req = {k: source[k] for k in ("sha256", "signatures")}
        req["limit_mm"] = nominal["process"]["measurements"]["stem_mm"] * 0.85
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            raw = critic._artifact(path.parent, path.name, 32 * 1024**2)
            require(attachment.digest(raw) == req["sha256"], "stale counterexample")
            (work / "assembly.step").write_bytes(raw)
            records.append(
                thread._worker(work, "cad.counterexample_worker", req, "record.json")
            )
    assessment = challenge(shaft, meta["reinspection"], *records)
    write(
        folder / "counterexamples.json",
        {
            "records": records,
            "assessment": assessment,
            "revision_id": key(meta),
            "release": "HOLD",
        },
    )
    return assessment


def verify(folder, nominal, shaft):
    record = read(folder, "counterexamples.json")
    meta = read(folder / "Concept", "candidate.step.json")
    require(
        record["revision_id"] == key(meta) and record["release"] == "HOLD",
        "unbound service revision",
    )
    for result, source in zip(
        record["records"],
        (nominal["process"]["request"], meta["reinspection_request"]),
        strict=True,
    ):
        request = {k: source[k] for k in ("sha256", "signatures")}
        request["limit_mm"] = nominal["process"]["measurements"]["stem_mm"] * 0.85
        require(
            result["request_id"] == key(request)
            and result["step_sha256"] == source["sha256"],
            "wrong revision counterexample",
        )
    require(
        record["assessment"]
        == challenge(shaft, meta["reinspection"], *record["records"]),
        "altered service assessment",
    )
    return record["assessment"]
