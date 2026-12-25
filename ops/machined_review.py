"""Independently reopen each finished compound; assess torque without friction credit."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import (
    attachment,
    clamp,
    critic,
    face_drive,
    face_friction,
    face_tolerance,
    fastener,
    flank_contact,
    joint_strength,
    lug_couple,
    lug_finish,
    plate_sheet,
    recipes,
    thread,
)
from data_gen.isolation import ROOT
from data_gen.strict import key

from . import face_machining, flange_access, thread_study
from .strength_study import read
from .vehicle_checks import require


def inspect(folder, joint, installed, *, offset_um=25, size_delta=0):
    raw = critic._artifact(folder, "assembly.step", thread_study.LIMIT)
    d = joint["hardware_recipe"]["dimensions"]
    p = face_drive.Profile.read(d)
    digest = attachment.digest(raw)
    sig = installed["signatures"]
    require(
        digest == installed["sha256"] and sig.keys() == joint["members"].keys(),
        "changed finished assembly",
    )
    request = {
        "sha256": digest,
        "radius_mm": d["pitch_radius"] - p.shift,
        "signatures": {k: sig[k] for k in ("hub", "plate")},
        "solids": len(sig),
        "profile": asdict(p),
        "finished": True,
        "offset_controls": True,
    }
    access = {
        **joint["access"]["request"],
        "sha256": digest,
        "signatures": sig,
        "bound_threads": True,
    }
    if offset_um != 25 or size_delta:
        request.update(offset_um=offset_um, size_delta_mm=size_delta)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "assembly.step").write_bytes(raw)
        measured = thread._worker(work, "cad.face_drive_worker", request, "face.json")
        engagement = lug_finish.verify(
            request, measured, d, offset_um=offset_um, size_delta=size_delta
        )
        sockets = thread._worker(work, "cad.socket_worker", access, "access.json")
        require(not flange_access.verify(access, sockets), "blocked socket")
    # Remove only the two sharp lands from the source wall list. The
    # finished lands have nonplanar neighbors and are measured separately.
    points = face_drive.centers(
        2 * d["pitch_radius"], d["holes"], d["phase"], shift=p.shift
    )
    for part in ("plate", "hub"):
        walls = joint["assembly"]["walls"][part]
        sharp = face_drive.lands(walls, points, pocket=part == "plate", profile=p)
        remaining = list(measured["walls"][part])
        for row in walls:
            if row in sharp:
                continue
            (match,) = [
                w
                for w in remaining
                if w["axis"] == row["axis"]
                and w["inward"] == row["inward"]
                and abs(w["radius_mm"] - row["radius_mm"]) < 1e-6
                and all(
                    math.dist(a, b) < 1e-6
                    for a, b in zip(w["rims_mm"], row["rims_mm"], strict=True)
                )
            ]
            remaining.remove(match)
        require(not remaining, "changed flange walls")
    return {
        "request": request,
        "measured": measured,
        "straight_mm": engagement,
        "socket_id": key(sockets),
        "approaches": 2 * len(sockets["stations"]),
        "flanks": flank_contact.check(folder, joint, digest),
    }


def run(source, stock, study, expected):
    for root in (source, stock, study):
        recipes.private(root)
    summary = read(study)
    parent = read(stock)
    designs = face_machining.jobs(source)
    require(
        key(summary) == expected
        and key(parent) == summary["stock_id"]
        and summary["schema"] == "face-machining/1"
        and summary["cases"].keys() == parent["cases"].keys() == designs.keys(),
        "unexpected machining study",
    )
    policy = clamp.Policy(**read(ROOT / "examples", "low-friction.json"))
    materials = [
        joint_strength.Policy(**read(ROOT / "examples", f"joint-{name}.json"))
        for name in ("strength", "adverse")
    ]

    def review(name):
        load, dims, _, hardware, _ = designs[name]
        pattern, stack, recipe = hardware
        label = name + "-installed"
        joint = read(stock / label, "joint.json")
        case = parent["cases"][name]
        record = summary["cases"][name]
        folder = study / "threaded" / label
        installed = read(folder, "installation.json")
        require(
            case["status"] == "pass"
            and not case["failures"]
            and key(joint) == case["joint"]["joint_id"] == record["source_id"]
            and key(recipe) == key(joint["hardware_recipe"])
            and key(installed) == record["installation_id"]
            and record["assembly_sha256"] == installed["sha256"]
            and attachment.digest(
                critic._artifact(stock / label, "assembly.step", thread_study.LIMIT)
            )
            == joint["assembly_sha256"],
            "changed installation",
        )
        plate = plate_sheet.dimensions(joint)
        d = recipe["dimensions"]
        clearance = fastener.plan(pattern, stack)["min_radial_mm"]
        p, search = lug_finish.select(
            pattern,
            stack,
            dims["flange"],
            d["plate_inner"],
            clearance,
            load[1],
            policy.factor,
        )
        require(
            p == face_drive.Profile.read(d)
            and abs(plate["od"] - dims["flange"]) < 1e-6
            and clearance == joint["stack"]["min_radial_mm"],
            "changed sized envelope",
        )
        evidence = inspect(folder, joint, installed)
        (seat,) = [
            r["seat"]
            for r in joint["assembly"]["pairs"]
            if set(r["parts"]) == {"plate", "hub"}
        ]
        area = evidence["measured"]["seat_mm2"]
        b = p.radius + p.gap
        require(
            math.isclose(
                seat["area_mm2"] - area,
                math.tau * ((b + lug_finish.MOUTH) ** 2 - b**2),
                abs_tol=1e-5,
            ),
            "wrong seat loss",
        )
        seat["area_mm2"] = area
        joint["mouth_chamfer_mm"] = lug_finish.MOUTH
        joint["assembly_sha256"] = installed["sha256"]
        estimate = clamp.screen(joint, installed, *load[1:3], policy)
        ratings = [
            joint_strength.screen(joint, installed, *load[1:3], policy, m)
            for m in materials
        ]
        retention = [joint_strength.retention(v, estimate["window"]) for v in ratings]
        args = (
            plate["pcd"],
            plate["od"],
            plate["id"] / 2,
            len(plate["holes"]),
            plate["thickness"],
            pattern.top,
            clearance,
            load[1],
            policy.factor,
        )
        target = lug_finish.check(p, *args)
        failures = {}
        for um in range(25, 31):
            failures[str(um)] = (
                ["running_clearance"]
                if p.gap - 0.010 - um / 1000 <= 1e-6
                else lug_finish.check(p, *args, offset=um / 1000)["failures"]
            )
        return {
            "search": search,
            "evidence": evidence,
            "plate": plate,
            "sheet": plate_sheet.render(joint).decode(),
            "target": target,
            "failures_by_um": failures,
            "retention": retention,
            "friction_only": [v["status"] for v in ratings],
            "face": face_friction.compare(joint, estimate, policy),
            "inputs": estimate["inputs"],
            "friction_credit": 0,
        }

    with ThreadPoolExecutor(max_workers=5) as pool:
        cases = dict(zip(designs, pool.map(review, designs), strict=True))
    couples = {}
    for name, row in cases.items():
        p = face_drive.Profile(**row["search"]["selected"])
        load, _, _, hardware, _ = designs[name]
        pattern, stack, _ = hardware
        args = (
            pattern.pitch_radius - p.shift,
            load[1],
            policy.factor,
            fastener.plan(pattern, stack)["min_radial_mm"],
            p.shift,
        )
        if (*args, p) not in couples:
            couples[*args, p] = lug_couple.sweep(
                *args, profile=p, land_loss=lug_finish.LAND_LOSS
            )
        row["couple"] = couples[*args, p]
    paired = []
    widths = {}
    for i in range(16):
        rows = [cases[f"{i:02}-{k}"] for k in ("nominal", "short")]
        windows = [v for row in rows for v in row["retention"]]
        width = min(v["maximum_target_per_bolt_n"] for v in windows) - max(
            v["minimum_target_per_bolt_n"] for v in windows
        )
        widths[f"{i:02}"] = width
        if width >= 0 and all(
            not row["target"]["failures"]
            and face_tolerance.balanced(row["couple"], row["target"]["loads"])
            for row in rows
        ):
            paired.append(i)
    return {
        "study_id": expected,
        "cases": cases,
        "paired": paired,
        "widths_n": widths,
        "manufacturing_qualified": False,
        "release": "HOLD",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "stock", "study"):
        parser.add_argument(name, type=Path)
    parser.add_argument("expected")
    print(json.dumps(run(**vars(parser.parse_args())), sort_keys=True, allow_nan=False))
