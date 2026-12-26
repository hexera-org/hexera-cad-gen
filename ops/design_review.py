"""Internal DR02 checks. Neither a human review nor a manufacturing release."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from data_gen.cad import (
    clamp,
    face_drive,
    face_tolerance,
    joint_strength,
    lug_finish,
    plate_sheet,
    recipes,
    review_gate,
)
from data_gen.isolation import ROOT
from data_gen.strict import key

from . import design_revision as dr
from . import machined_review, reserve_study, root_review
from .strength_study import read
from .vehicle_checks import require


def motion(rows):
    if set(rows) != {"uniform", "tip_biased"}:
        raise ValueError("both load distributions required")
    failures = []
    for law, values in rows.items():
        if not 0 < values["reversal_deg"] <= face_tolerance.LIMITS["reversal_deg"]:
            failures.append(law + "_reversal")
        if not values["bolt_reserve_mm"] > 0:
            failures.append(law + "_bolt_clearance")
    return failures


def mechanical(p, plate, base, clearance, torque, factor, error):
    args = (
        plate["pcd"],
        plate["od"],
        plate["id"] / 2,
        len(plate["holes"]),
        plate["thickness"],
        base,
        clearance,
        torque,
        factor,
    )
    target = lug_finish.check(p, *args, radial_error=error)
    loads = target["loads"]
    arm = plate["pcd"] / 2 - p.shift
    require(abs(loads["engagement_mm"] - 3.01) < 1e-6, "unexpected land")
    failures = list(target["failures"])
    sections = {}
    laws = ("uniform", "tip_biased")
    for root in (0.13, 0.15, 0.17):
        req = {
            "radius_mm": p.radius - error,
            "root_mm": root,
            "web_mm": round(loads["web_mm"], 8),
            "base_mm": base,
            "force_n": loads["one_lug_force_n"],
            "modulus_mpa": 70000,
            "nu": 0.30,
        }
        result = root_review.section(req)
        require(result["refined"], "unresolved section")
        fine = result["measured"]["meshes"][-1]
        response = {
            law: root_review.sensitivity(target, p, arm, clearance, fine, law)
            for law in laws
        }
        failures.extend(motion(response))
        sections[str(root)] = {**result, "motion": response}
    coupled = {}
    for law in laws:
        compliance = (
            max(
                row["measured"]["meshes"][-1][law]["work_deflection_mm"]
                for row in sections.values()
            )
            / loads["one_lug_force_n"]
        )
        sweep = root_review.coupled(
            (p, arm, clearance, torque, factor, 25, error, compliance)
        )
        if not face_tolerance.balanced(sweep, loads):
            failures.append(law + "_couple")
        coupled[law] = sweep
    return {
        "target": target,
        "sections": sections,
        "coupled": coupled,
        "flange_failures": sorted(set(failures)),
        "local_strength": "unqualified",
    }


def inspect(study, name, case, kind, policy, materials):
    label = name + "-installed"
    folder = study / "threaded" / kind / label
    j = read(study / label, "joint.json")
    record = case["corners"][kind]
    inst = read(folder, "installation.json")
    product = read(study / name, "product.json")
    recipe = read(study / name, "recipe.json")
    dims = recipe["dimensions"]
    p = dr.PROFILES[name[:2]]
    require(
        key(inst) == record["installation_id"]
        and inst["sha256"] == record["assembly_sha256"]
        and key(j) == record["source_id"] == case["stock"]["joint"]["joint_id"]
        and key(product) == j["source_id"]
        and key(recipe) == product["recipe_id"]
        and face_drive.Profile.read(dims)
        == p
        == face_drive.Profile.read(j["hardware_recipe"]["dimensions"]),
        "unbound revision",
    )
    delta = dr.CORNERS[kind]
    evidence = machined_review.inspect(folder, j, inst, size_delta=delta)
    (seat,) = [
        row["seat"]
        for row in j["assembly"]["pairs"]
        if set(row["parts"]) == {"plate", "hub"}
    ]
    b = p.radius + p.gap
    area = evidence["measured"]["seat_mm2"]
    require(
        math.isclose(
            seat["area_mm2"] - area,
            math.tau * ((b + lug_finish.MOUTH - delta) ** 2 - b**2),
            abs_tol=1e-5,
        ),
        "changed seated area",
    )
    seat["area_mm2"] = area
    j.update(
        mouth_chamfer_mm=lug_finish.MOUTH,
        lug_size_delta_mm=delta,
        assembly_sha256=inst["sha256"],
    )
    loads = case["load"][1:3]
    estimate = clamp.screen(j, inst, *loads, policy)
    ratings = [joint_strength.screen(j, inst, *loads, policy, m) for m in materials]
    result = {
        "evidence": evidence,
        "retention": [joint_strength.retention(v, estimate["window"]) for v in ratings],
        "friction_only": [v["status"] for v in ratings],
    }
    if kind == "nominal":
        process = review_gate.inspect(folder, inst, dims, p)
        require(
            abs(process["keeper_hub_mm"] - case["stock"]["keeper"]["centered_onset_mm"])
            < 1e-5,
            "keeper mismatch",
        )
        result.update(
            process=process,
            sheet=plate_sheet.render(j).decode(),
            bom=plate_sheet.bom(j).decode(),
        )
    return result


def run(machining, study, expected):
    recipes.private(study)
    prior, _, stock = reserve_study.parents(machining)
    return inspect_jobs(study, expected, prior, stock, reserve_study.REVIEW)


def inspect_jobs(study, expected, prior, stock, parent_id):
    summary = read(study)
    names = [i + "-" + label for i in dr.PROFILES for label in ("nominal", "short")]
    require(
        key(summary) == expected
        and summary["schema"] == "design-revision/2"
        and summary["parent"] == parent_id
        and set(summary["cases"]) == set(names)
        and summary["corners_mm"] == dr.CORNERS
        and summary["keeper_gap_mm"] == dr.KEEPER_GAP,
        "wrong revision",
    )
    policy = clamp.Policy(**read(ROOT / "examples", "low-friction.json"))
    materials = [
        joint_strength.Policy(**read(ROOT / "examples", f"joint-{k}.json"))
        for k in ("strength", "adverse")
    ]
    cases = {}
    models = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {
            (name, kind): pool.submit(
                inspect, study, name, summary["cases"][name], kind, policy, materials
            )
            for name in names
            for kind in dr.CORNERS
        }
        for name in names:
            family = name[:2]
            case = summary["cases"][name]
            old = prior["cases"][name]
            j = read(study / (name + "-installed"), "joint.json")
            plate = plate_sheet.dimensions(j)
            d = j["hardware_recipe"]["dimensions"]
            base = round(j["stack"]["grip_mm"] - 2 * d["washer"] - d["plate"], 8)
            torque = case["load"][1]
            require(
                case["stock"]["status"] == "pass"
                and case["load"][1:3]
                == [old["inputs"]["torque_nm"], old["inputs"]["axial_n"]]
                and abs(plate["od"] - old["plate"]["od"]) < 1e-6
                and (
                    plate["holes"] == old["plate"]["holes"]
                    if stock is not None
                    else (
                        len(plate["holes"]) == old["plate"]["count"]
                        and abs(plate["pcd"] - old["plate"]["pcd"]) < 1e-6
                    )
                ),
                "changed envelope",
            )
            args = (
                dr.PROFILES[family],
                plate,
                base,
                j["stack"]["min_radial_mm"],
                torque,
                policy.factor,
            )
            model_id = key([asdict(args[0]), *args[1:]])
            if model_id not in models:
                models[model_id] = {
                    label: mechanical(*args, error)
                    for label, error in (("control", 0.005), ("proposed", dr.SIZE))
                }
            cases[name] = {
                "model": model_id,
                "keeper_before": stock["cases"][name]["keeper"]
                if stock is not None
                else None,
                "keeper_after": case["stock"]["keeper"],
                "corners": {k: jobs[name, k].result() for k in dr.CORNERS},
            }
    windows = {}
    for family in dr.PROFILES:
        rows = [v for k, v in cases.items() if k.startswith(family)]
        intervals = [
            w for v in rows for c in v["corners"].values() for w in c["retention"]
        ]
        width = min(v["maximum_target_per_bolt_n"] for v in intervals) - max(
            v["minimum_target_per_bolt_n"] for v in intervals
        )
        require(len(intervals) == 12 and width > 0, "no shared axial interval")
        windows[family] = width
    volumes = {}
    if stock is None:
        from data_gen.cad import lug_volume

        for family, profile in dr.PROFILES.items():
            design = family + "-nominal"
            torque = summary["cases"][design]["load"][1]
            corner = cases[design]["corners"]["nominal"]
            arm = corner["evidence"]["request"]["radius_mm"]
            volumes[family] = {
                **lug_volume.screen(profile, arm, torque, policy.factor),
                "source_sha256": corner["evidence"]["request"]["sha256"],
            }
    return {
        **({"local_3d": volumes} if volumes else {}),
        "study_id": expected,
        "models": models,
        "cases": cases,
        "common_widths_n": windows,
        "external_reviews": [],
        "release": "HOLD",
        "manufacturing_qualified": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("machining", type=Path)
    parser.add_argument("study", type=Path)
    parser.add_argument("expected")
    print(json.dumps(run(**vars(parser.parse_args())), sort_keys=True, allow_nan=False))
