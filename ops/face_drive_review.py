"""Recheck the positive-drive evidence and compare friction, fit and compliance."""

import argparse
import json
import math
from dataclasses import replace
from pathlib import Path

from data_gen.cad import (
    attachment,
    clamp,
    critic,
    face_drive,
    face_tolerance,
    fastener,
    joint_strength,
    lug_contact,
    lug_couple,
    plate_sheet,
    recipes,
)
from data_gen.isolation import ROOT
from data_gen.strict import key

from . import face_drive_study, flange_access, thread_study
from .strength_study import read
from .vehicle_checks import require


def friction(joint, installed, load, policy, materials):
    result = {}
    for mu in (0.08, 0.10, 0.12, 0.14, 0.145, 0.15):
        ratings = [
            joint_strength.screen(
                joint, installed, load[1], load[2], replace(policy, friction=mu), p
            )
            for p in materials
        ]
        result[str(mu)] = [
            max(v["minimum_target_per_bolt_n"] for v in ratings),
            min(v["maximum_target_per_bolt_n"] for v in ratings),
        ]
    return result


def run(source, study, *, expected):
    for folder in (source, study):
        recipes.private(folder)
    summary = read(study)
    threaded = read(study / "threaded")
    require(
        key(summary) == expected
        and summary["parent"] == face_drive_study.PARENT
        and key(threaded) == summary["threaded_id"],
        "unexpected drive study",
    )
    policy = clamp.Policy(**read(ROOT / "examples", "low-friction.json"))
    materials = [
        joint_strength.Policy(**read(ROOT / "examples", f"joint-{name}.json"))
        for name in ("strength", "adverse")
    ]
    checks = {}
    couples = {}
    windows = {}
    identities = {}
    tolerant = summary["schema"] == "face-drive-25um/1"
    for name, root, label, old, args in face_drive_study.inputs(
        source, relieved=tolerant, tolerant=tolerant
    ):
        load, dims, _, hardware, original = args
        case, record = summary["cases"][name], threaded["cases"][name]
        require(
            case["status"] == "pass"
            and case["keeper"]["meets_shift_control"]
            and case["keeper"]["results"][-1]["wire_shift_mm"] == 1.1,
            "missing drive check",
        )
        folder = name + "-installed"
        joint = read(study / folder, "joint.json")
        installed = read(study / "threaded" / folder, "installation.json")
        product = read(study / name, "product.json")
        recipe = read(study / name, "recipe.json")
        i, height = name.split("-")
        identity = (key(recipe), key(joint["hardware_recipe"]))
        require(
            identities.setdefault(i, identity) == identity
            and key(recipe) == product["recipe_id"]
            and product["overrides"]
            == (
                {"height": recipe["dimensions"]["height"] - 2}
                if height == "short"
                else {}
            ),
            "changed paired geometry",
        )
        require(
            key(joint) == case["joint"]["joint_id"] == record["source_id"]
            and key(installed) == record["installation_id"]
            and installed["sha256"] == record["assembly_sha256"]
            and read(study / "threaded" / folder, "clamp.json") == record
            and key(product) == joint["source_id"] == case["product_id"]
            and all(
                product["members"][k] == original["members"][k]
                for k in ("pin", "shaft", "keeper")
            ),
            "changed drive evidence",
        )
        access = joint["access"]
        require(
            not flange_access.verify(access["request"], access["measurements"])
            and attachment.digest(critic._artifact(study / folder, "assembly.step"))
            == joint["assembly_sha256"]
            == access["request"]["sha256"],
            "changed socket evidence",
        )
        evidence = face_drive.inspect(
            study / "threaded" / folder,
            joint,
            record["assembly_sha256"],
            offset_controls=tolerant,
        )
        drive = record["face_drive"]
        plate = plate_sheet.dimensions(joint)
        d = joint["hardware_recipe"]["dimensions"]
        profile = face_drive.Profile.read(d)
        require(tolerant == (profile is not None), "wrong tolerance mode")
        require(
            critic._artifact(study / folder, "plate.svg") == plate_sheet.render(joint)
            and critic._artifact(study / folder, "parts.csv") == plate_sheet.bom(joint),
            "changed plate drawing or parts list",
        )
        if tolerant:
            saved = drive["evidence"]
            face_drive.verify_motion(saved["request"], saved["measured"])
            require(
                {**saved["request"], "offset_controls": True} == evidence["request"]
                and {
                    **saved["measured"],
                    "request_id": key(evidence["request"]),
                    "displaced": evidence["measured"]["displaced"],
                }
                == evidence["measured"],
                "different nominal controls",
            )
        require(
            (tolerant or evidence == drive["evidence"])
            and face_drive.assess(joint, evidence, plate, load[1], policy)
            == {k: v for k, v in drive.items() if k not in ("retention", "evidence")},
            "different torque witness",
        )
        old_folder = label + "-installed"
        old_joint = read(root / old_folder, "joint.json")
        old_thread = root / "threaded" / old_folder
        old_installed = read(old_thread, "installation.json")
        require(
            key(old_installed) == old["installation_id"]
            and attachment.digest(
                critic._artifact(old_thread, "assembly.step", thread_study.LIMIT)
            )
            == old["assembly_sha256"],
            "changed comparison stack",
        )
        comparison = friction(old_joint, old_installed, load, policy, materials)
        current = friction(joint, installed, load, policy, materials)
        for p in materials:
            rating = joint_strength.screen(
                joint, installed, load[1], load[2], policy, p
            )
            axial = joint_strength.retention(rating, record["window"])
            require(
                axial
                == (
                    drive["retention"]
                    if p == materials[1]
                    else summary["checks"][name]["base_retention"]
                ),
                "changed axial retention",
            )
            windows.setdefault(i, []).append(axial)
        (prior_seat,) = [
            v["seat"]["area_mm2"]
            for v in old_joint["assembly"]["pairs"]
            if set(v["parts"]) == {"plate", "hub"}
        ]
        prior_plate = plate_sheet.dimensions(old_joint)
        growth = math.pi * (plate["od"] ** 2 - prior_plate["od"] ** 2) / 4
        loss = prior_seat + growth - evidence["measured"]["seat_mm2"]
        pocket_r = profile.radius + profile.gap if profile else 4.04
        require(
            math.isclose(loss, 2 * math.pi * pocket_r**2, abs_tol=1e-5),
            "unexpected seat loss",
        )
        r = evidence["request"]["radius_mm"]
        shift = joint["hardware_recipe"]["dimensions"].get("lug_inset", 1.5)
        clearance = joint["stack"]["min_radial_mm"]
        model = (r, load[1], policy.factor, clearance, shift)
        cache_key = (*model, profile)
        target = face_tolerance.TARGET if tolerant else 0.015
        detail = {}
        if tolerant:
            pattern, stack, expected_recipe = hardware
            selected, search = face_tolerance.select(
                pattern,
                stack,
                dims["flange"],
                d["plate_inner"],
                fastener.plan(pattern, stack)["min_radial_mm"],
                load[1],
                policy.factor,
            )
            require(
                selected == profile
                and key(expected_recipe) == key(joint["hardware_recipe"])
                and face_drive.Profile.read(recipe["dimensions"]) == profile
                and abs(plate["od"] - dims["flange"]) < 1e-5,
                "different sized profile",
            )
            envelope = face_tolerance.envelope(joint, plate, load[1], policy.factor)
            require(
                envelope["target"] == record["combined_25um"],
                "changed combined envelope",
            )
            detail = {
                "offset_evidence": evidence,
                "search": search,
                "envelope": envelope,
                "annular_growth_mm2": growth,
            }
        if cache_key not in couples:
            couples[cache_key] = lug_couple.sweep(*model, profile=profile)
        elastic = {
            str(k): lug_contact.challenge(
                r,
                load[1],
                policy.factor,
                clearance,
                stiffness=k,
                shift=shift,
                offset=target,
                profile=profile,
            )
            for k in (4375, 8750, 17500)
        }
        fits = {
            str(offset): face_drive.floating(
                r, clearance, offset=offset, shift=shift, profile=profile
            )
            for offset in (0.015, 0.025, 0.030)
        }
        checks[name] = {
            "original": comparison,
            "revised": current,
            "elastic": elastic,
            "couple": couples[cache_key],
            "fit": fits,
            "seat_loss_mm2": 2 * math.pi * pocket_r**2,
            **detail,
            "stations": record["stations"],
        }
    require(len(checks) == 32, "missing paired comparison")
    for i, intervals in windows.items():
        width = min(v["maximum_target_per_bolt_n"] for v in intervals) - max(
            v["minimum_target_per_bolt_n"] for v in intervals
        )
        if int(i) in summary["paired"]:
            require(
                len(intervals) == 4
                and width == summary["widths_n"][i]
                and width >= 0
                and all(
                    threaded["cases"][i + "-" + s]["status"] == "screen_pass"
                    for s in ("nominal", "short")
                ),
                "inconsistent paired result",
            )
    groups = {}
    for category in ("original", "revised", "elastic", "fit"):
        groups[category] = {}
        for setting in checks["00-nominal"][category]:
            passed = []
            for i in range(16):
                both = [
                    checks[f"{i:02}-{s}"][category][setting]
                    for s in ("nominal", "short")
                ]
                if category in ("original", "revised"):
                    ok = max(v[0] for v in both) <= min(v[1] for v in both)
                elif category == "elastic":
                    ok = i in summary["paired"] and all(not v["failures"] for v in both)
                else:
                    ok = i in summary["paired"] and all(
                        v["status"] == "clear" for v in both
                    )
                if ok:
                    passed.append(i)
            groups[category][setting] = passed
    return {
        "schema": "face-review-25um/1" if tolerant else "face-review/1",
        **(
            {"combined": face_tolerance.paired(checks, summary["paired"])}
            if tolerant
            else {}
        ),
        "study_id": expected,
        "cases": checks,
        "groups": groups,
        "rigid": summary["paired"],
        "release": "HOLD",
        "manufacturing_qualified": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("study", type=Path)
    parser.add_argument("--expected", required=True)
    print(json.dumps(run(**vars(parser.parse_args())), sort_keys=True, allow_nan=False))
