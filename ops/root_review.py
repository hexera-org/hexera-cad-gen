"""Local elastic sensitivity of the pinned face drives, not an assembly rating."""

import argparse
import json
import math
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import clamp, face_drive, lug_couple, lug_finish, thread
from data_gen.isolation import ROOT
from data_gen.strict import key

from . import reserve_review, reserve_study
from .strength_study import read
from .vehicle_checks import require


def section(request):
    with TemporaryDirectory() as tmp:
        measured = thread._worker(
            Path(tmp), "cad.lug_section_worker", request, "section.json"
        )
    rows = measured["meshes"]
    require(
        [r["divisions"] for r in rows] == [4, 8, 12]
        and rows[0]["elements"] < rows[1]["elements"] < rows[2]["elements"],
        "incomplete refinement",
    )
    changes = {}
    for load in ("uniform", "tip_biased"):
        for row in rows:
            values = row[load]
            x, y = values["xy_mm"]
            f = request["root_mm"]
            r = request["radius_mm"]
            require(
                r <= abs(x) <= r + f
                and 0 <= y <= f
                and abs(math.hypot(abs(x) - r - f, y - f) - f) < 1e-6
                and values["balance_error"] < 1e-7,
                "unverified root sample",
            )
        changes[load] = {
            k: abs(rows[-2][load][k] / rows[-1][load][k] - 1)
            for k in ("root_mpa", "work_deflection_mm")
        }
    return {
        "request": request,
        "measured": measured,
        "relative_change": changes,
        "refined": all(
            v["root_mpa"] < 0.05 and v["work_deflection_mm"] < 0.01
            for v in changes.values()
        ),
    }


def sensitivity(target, profile, arm, clearance, finest, mode):
    """Alternative compliance assumption. Replace, never add, the prior beam term."""
    elastic = max(target["elastic"], key=lambda v: v["reversal_bound_deg"])
    rigid = target["loads"]["loose_gap_mm"]
    foundation = rigid + elastic["contact_deflection_mm"]
    allowed = 2 * arm * math.sin(math.radians(0.5) / 4)
    travel = foundation + finest[mode]["work_deflection_mm"]
    return {
        "available_local_motion_mm": allowed - foundation,
        "beam_mm": elastic["cantilever_mm"],
        "reversal_deg": 4 * math.degrees(math.asin(travel / (2 * arm))),
        "bolt_reserve_mm": clearance
        - travel * math.hypot(1, (arm + profile.shift) / arm),
    }


def coupled(job):
    """Use a common section compliance for both contacts, no beam in series."""
    profile, arm, clearance, torque, factor, um, radial, compliance = job
    return lug_couple.sweep(
        arm,
        torque,
        factor,
        clearance,
        profile.shift,
        profile=profile,
        land_loss=lug_finish.LAND_LOSS,
        position=um / 1000,
        radial_error=radial,
        compliance=compliance,
    )


def screen(cases, checks, prior, factor):
    # For each setting and pressure law choose the most compliant of the
    # three resolved fillet radii. Keep the original one-lug veto separate.
    jobs = {}
    references = {}
    for name in prior["cases"]:
        for um in (25, *reserve_study.ALLOCATIONS):
            for mode in ("uniform", "tip_biased"):
                choices = []
                for root in (0.13, 0.15, 0.17):
                    index, _, target, p, arm, clearance = cases[f"{name}/{um}/{root}"]
                    section = checks[index]
                    require(section["refined"], "unresolved section refinement")
                    load = section["measured"]["meshes"][-1][mode]
                    choices.append(
                        (
                            load["work_deflection_mm"] / section["request"]["force_n"],
                            index,
                        )
                    )
                compliance, index = max(choices)
                torque = prior["cases"][name]["inputs"]["torque_nm"]
                job = (
                    p,
                    arm,
                    clearance,
                    torque,
                    factor,
                    um,
                    target["loads"]["radial_error_each_mm"],
                    compliance,
                )
                jobs[index + "/" + mode] = job
                references[f"{name}/{um}/{mode}"] = index + "/" + mode

    with ProcessPoolExecutor(max_workers=4) as pool:
        rows = dict(zip(jobs, pool.map(coupled, jobs.values()), strict=True))
    return {"references": references, "sweeps": rows}


def run(source):
    prior, parent, _ = reserve_study.parents(source)

    policy = clamp.Policy(**read(ROOT / "examples", "low-friction.json"))
    modulus = read(ROOT / "examples", "joint-strength.json")["member_modulus_mpa"]
    jobs = {}
    cases = {}
    models = {}
    # Use the measured nominal bearing land and minimum lug radius for
    # each allocated error. The nominal FE section is not a STEP solid.
    for name, row in prior["cases"].items():
        joint = read(source / "stock" / (name + "-installed"), "joint.json")
        require(key(joint) == parent["cases"][name]["source_id"], "changed root source")
        d = joint["hardware_recipe"]["dimensions"]
        p = face_drive.Profile.read(d)
        base = joint["stack"]["grip_mm"] - 2 * d["washer"] - d["plate"]
        arm = d["pitch_radius"] - p.shift
        clearance = joint["stack"]["min_radial_mm"]
        for um in (25, *reserve_study.ALLOCATIONS):
            data = (
                row
                if um == 25
                else reserve_review.analyze(joint, row, um, policy, models)
            )
            target = data["target"]
            loads = target["loads"]
            require(
                not target["failures"] and abs(loads["engagement_mm"] - 3.01) < 1e-6,
                "unbound land",
            )
            for root in (0.13, 0.15, 0.17):
                request = {
                    "radius_mm": p.radius - loads["radial_error_each_mm"],
                    "root_mm": root,
                    "web_mm": round(loads["web_mm"], 8),
                    "base_mm": round(base, 8),
                    "force_n": round(loads["one_lug_force_n"], 8),
                    "modulus_mpa": modulus,
                    "nu": 0.30,
                }
                index = key(request)
                jobs[index] = request
                ratio = (
                    data["couple"]["worst"]["force_each_n"]["force_each_n"]
                    / loads["one_lug_force_n"]
                )
                cases[f"{name}/{um}/{root}"] = (index, ratio, target, p, arm, clearance)
    with ThreadPoolExecutor(max_workers=3) as pool:
        checks = dict(zip(jobs, pool.map(section, jobs.values()), strict=True))
    results = {}
    for name, (index, ratio, target, p, arm, clearance) in cases.items():
        check = checks[index]
        finest = check["measured"]["meshes"][-1]
        result = {
            "section_id": index,
            "nominal_equivalent_mpa": target["loads"]["root_equivalent_mpa"],
            "refined": check["refined"],
        }
        for mode in ("uniform", "tip_biased"):
            result[mode] = {
                "local_mpa": finest[mode]["root_mpa"],
                "couple_scaled_mpa": finest[mode]["root_mpa"] * ratio,
                **sensitivity(target, p, arm, clearance, finest, mode),
            }
        results[name] = result
    return {
        "schema": "lug-section/1",
        "coupled": screen(cases, checks, prior, policy.factor),
        "parent": reserve_study.REVIEW,
        "sections": checks,
        "cases": results,
        "release": "HOLD",
        "manufacturing_qualified": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    print(json.dumps(run(parser.parse_args().source), sort_keys=True, allow_nan=False))
