"""Reopen both size corners, displace each lug and challenge free-plate reversal."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from data_gen.cad import (
    clamp,
    face_drive,
    face_tolerance,
    joint_strength,
    lug_couple,
    lug_finish,
    recipes,
)
from data_gen.isolation import ROOT
from data_gen.strict import key

from . import machined_review, reserve_study
from .strength_study import read
from .vehicle_checks import require


def analyze(joint, baseline, um, policy, couples):
    d = joint["hardware_recipe"]["dimensions"]
    p = face_drive.Profile.read(d)
    plate = baseline["plate"]
    torque = baseline["inputs"]["torque_nm"]
    clearance = joint["stack"]["min_radial_mm"]
    thick = joint["stack"]["grip_mm"] - 2 * d["washer"] - d["plate"]
    args = (
        plate["pcd"],
        plate["od"],
        plate["id"] / 2,
        len(plate["holes"]),
        plate["thickness"],
        thick,
        clearance,
        torque,
        policy.factor,
    )
    require(lug_finish.check(p, *args) == baseline["target"], "changed 25 um reference")
    position = um / 1000
    size = reserve_study.ALLOCATIONS[um] / 1000
    old = (
        ["running_clearance"]
        if p.gap - 0.01 - position <= 1e-6
        else lug_finish.check(p, *args, offset=position)["failures"]
    )
    require(old == baseline["failures_by_um"][str(um)], "changed control")
    screen = lug_finish.check(p, *args, offset=position, radial_error=size)
    model = (d["pitch_radius"] - p.shift, torque, policy.factor, clearance, p.shift)
    index = (*model, p, um)
    if index not in couples:
        couples[index] = lug_couple.sweep(
            *model,
            profile=p,
            land_loss=lug_finish.LAND_LOSS,
            position=position,
            radial_error=size,
        )
    couple = couples[index]
    return {
        "target": screen,
        "couple": couple,
        "control_5um_failures": old,
        "balanced": face_tolerance.balanced(couple, screen["loads"]),
    }


def inspect(source, study, base, record, name, corner, um, delta, policy, materials):
    label = name + "-installed"
    joint = read(source / "stock" / label, "joint.json")
    folder = study / "threaded" / corner / label
    installed = read(folder, "installation.json")
    require(
        record["offset_um"] == um
        and record["size_delta_mm"] == delta
        and key(joint) == record["source_id"]
        and key(installed) == record["installation_id"]
        and installed["sha256"] == record["assembly_sha256"]
        and installed["solids"] == record["solids"] == len(joint["members"])
        and len(installed["stations"]) == record["stations"] == base["inputs"]["count"],
        "changed corner installation",
    )
    evidence = machined_review.inspect(
        folder, joint, installed, offset_um=um, size_delta=delta
    )
    p = face_drive.Profile.read(joint["hardware_recipe"]["dimensions"])
    b = p.radius + p.gap + lug_finish.MOUTH
    area = evidence["measured"]["seat_mm2"]
    require(
        math.isclose(
            area - base["evidence"]["measured"]["seat_mm2"],
            math.tau * (b**2 - (b - delta) ** 2),
            abs_tol=1e-5,
        ),
        "changed corner seating",
    )
    (seat,) = [
        row["seat"]
        for row in joint["assembly"]["pairs"]
        if set(row["parts"]) == {"plate", "hub"}
    ]
    seat["area_mm2"] = area
    joint.update(
        mouth_chamfer_mm=lug_finish.MOUTH,
        lug_size_delta_mm=delta,
        assembly_sha256=installed["sha256"],
    )
    loads = (base["inputs"]["torque_nm"], base["inputs"]["axial_n"])
    estimate = clamp.screen(joint, installed, *loads, policy)
    ratings = [
        joint_strength.screen(joint, installed, *loads, policy, m) for m in materials
    ]
    return {
        "evidence": evidence,
        "retention": [joint_strength.retention(v, estimate["window"]) for v in ratings],
        "friction_only": [v["status"] for v in ratings],
    }


def paired(cases, um):
    passed = []
    widths = {}
    for i in range(16):
        rows = [cases[f"{i:02}-{label}"][str(um)] for label in ("nominal", "short")]
        windows = [
            v
            for row in rows
            for kind in ("tight", "loose")
            for v in row[kind]["retention"]
        ]
        require(len(windows) == 8, "missing retention policy")
        width = min(w["maximum_target_per_bolt_n"] for w in windows) - max(
            w["minimum_target_per_bolt_n"] for w in windows
        )
        widths[f"{i:02}"] = width
        if width >= 0 and all(
            row["balanced"] and not row["target"]["failures"] for row in rows
        ):
            passed.append(i)
    return {"paired": passed, "common_widths_n": widths}


def run(source, study, expected):
    recipes.private(study)
    prior, parent, _ = reserve_study.parents(source)
    summary = read(study)
    jobs = {
        name + "/" + corner: (name, corner, um, delta)
        for name in prior["cases"]
        for corner, um, delta in reserve_study.corners()
    }
    require(
        key(summary) == expected
        and summary["schema"] == "face-reserve/1"
        and summary["parent"] == reserve_study.REVIEW
        and summary["cases"].keys() == jobs.keys(),
        "unexpected corner study",
    )
    policy = clamp.Policy(**read(ROOT / "examples", "low-friction.json"))
    materials = [
        joint_strength.Policy(**read(ROOT / "examples", f"joint-{name}.json"))
        for name in ("strength", "adverse")
    ]

    def scan(job):
        name, corner, um, delta = jobs[job]
        record = summary["cases"][job]
        require(
            record["source_id"] == parent["cases"][name]["source_id"],
            "changed corner design",
        )
        return inspect(
            source,
            study,
            prior["cases"][name],
            record,
            name,
            corner,
            um,
            delta,
            policy,
            materials,
        )

    cases = {}
    couples = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = pool.map(scan, jobs)
        for name, row in prior["cases"].items():
            joint = read(source / "stock" / (name + "-installed"), "joint.json")
            cases[name] = {
                str(um): analyze(joint, row, um, policy, couples)
                for um in reserve_study.ALLOCATIONS
            }
        for (name, corner, um, _), result in zip(jobs.values(), results, strict=True):
            cases[name][str(um)][corner.split("-")[1]] = result
    return {
        "study_id": expected,
        "cases": cases,
        "results": {str(um): paired(cases, um) for um in reserve_study.ALLOCATIONS},
        "models": len(couples),
        "friction_credit": 0,
        "manufacturing_qualified": False,
        "release": "HOLD",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("study", type=Path)
    parser.add_argument("expected")
    print(json.dumps(run(**vars(parser.parse_args())), sort_keys=True, allow_nan=False))
