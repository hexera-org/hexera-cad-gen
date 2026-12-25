"""Replace verified flange envelopes with synthetic mating threads and screen preload."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import (
    attachment,
    clamp,
    critic,
    face_drive,
    face_friction,
    face_tolerance,
    joint_strength,
    plate_sheet,
    recipes,
    thread,
)
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import coupling_pilot, thread_study
from .vehicle_checks import require

PARENT = "1ae8728ee8caf57de00df552ab0f7fd928bde3e3d43ce1ce34cd4b4e75e9f63d"
FRICTION = (0.08, 0.10, 0.15, 0.20, 0.25)


def upgrade(
    source, work, pairs, policy, *, check_face=False, strength=None, lugs=False
):
    """pairs maps configuration name to (verified smooth case, load tuple)."""
    require(
        not lugs or (check_face and strength is not None),
        "lug study requires both clamp models and strength",
    )
    masters = {}
    reports = {}
    jobs = {}
    for label, (case, load) in pairs.items():
        if "joint" not in case:
            reports[label] = {
                "status": "blocked",
                "failures": ["missing_joint", *case["failures"]],
            }
            continue
        name = label + "-installed"
        joint = loads(critic._artifact(source / name, "joint.json"))
        require(
            key(joint) == case["joint"]["joint_id"]
            and joint["source_id"] == case["product_id"],
            "changed smooth source",
        )
        pair = clamp.pair_for(joint)
        if pair not in masters:
            folder = work / f"pair-{len(masters)}"
            result = thread.run(folder, pair)
            raw = {
                k: critic._artifact(folder, k + ".step", thread_study.LIMIT)
                for k in thread.MEMBERS
            }
            allowance = pair.clearance(radial_error=0.015, lead_error=0.01)
            require(
                allowance["radial_interlock_mm"] > 0
                and allowance["distance_lower_mm"] > 0,
                "unverified thread fit",
            )
            masters[pair] = (
                raw,
                {"folder": folder.name, "pair": result, "adjusted": allowance},
            )
        jobs[name] = (case, load, joint, pair)

    def build(name, case, load, joint, pair):
        raw, reference = masters[pair]
        result = thread_study.install(
            source, work, name, case["joint"], pair, raw, check_interlock=True
        )
        installed = loads(critic._artifact(work / name, "installation.json"))
        require(
            key(installed) == result["installation_id"], "changed installed threads"
        )
        estimate = clamp.screen(joint, installed, load[1], load[2], policy)
        failures = list(case["failures"])
        if case["status"] != "pass" and not failures:
            failures.append("parent")
        inherited = list(failures)
        if estimate["window"]["status"] != "feasible":
            failures.append("preload_window")
        if check_face:
            face = face_friction.compare(joint, estimate, policy)
            estimate["face_pressure"] = face
            if face["window"]["status"] != "feasible":
                failures.append("face_preload_window")
        if strength is not None:
            rating = joint_strength.screen(
                joint, installed, load[1], load[2], policy, strength
            )
            estimate["strength"] = rating
            if rating["status"] != "feasible":
                failures.append("strength_window")
        if lugs:
            evidence = face_drive.inspect(work / name, joint, result["assembly_sha256"])
            drive = face_drive.assess(
                joint, evidence, plate_sheet.dimensions(joint), load[1], policy
            )
            retention = joint_strength.retention(rating, estimate["window"])
            estimate["friction_only_failures"] = failures[len(inherited) :]
            estimate["face_drive"] = {
                **drive,
                "evidence": evidence,
                "retention": retention,
            }
            failures = inherited + ["lug_" + f for f in drive["failures"]]
            d = joint["hardware_recipe"]["dimensions"]
            if face_drive.Profile.read(d):
                plate = plate_sheet.dimensions(joint)
                result25 = face_tolerance.installed(
                    joint, plate, load[1], policy.factor
                )
                estimate["combined_25um"] = result25
                failures.extend("combined_" + k for k in result25["failures"])
            if retention["status"] != "feasible":
                failures.append("axial_retention")
        sensitivity = {
            str(mu): clamp.window(
                **estimate["inputs"], policy=replace(policy, friction=mu)
            )
            for mu in FRICTION
        }
        record = {
            **result,
            **estimate,
            "master": reference["folder"],
            "sensitivity": sensitivity,
            "status": "blocked" if failures else "screen_pass",
            "failures": failures,
        }
        (work / name / "clamp.json").write_bytes(attachment.encode(record))
        return record

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {k: pool.submit(build, k, *v) for k, v in jobs.items()}
    reports.update(
        {k.removesuffix("-installed"): v.result() for k, v in futures.items()}
    )
    return {
        "schema": "flange-clamp/1",
        "masters": [v[1] for v in masters.values()],
        "cases": reports,
        "release": "HOLD",
        "manufacturing_qualified": False,
    }


def publish(work, output, summary, replay):
    (work / "summary.json").write_bytes(attachment.encode(summary))
    if not replay:
        work.rename(output)
        return
    for f in work.rglob("*"):
        if f.is_file():
            require(
                f.read_bytes()
                == critic._artifact(
                    output, str(f.relative_to(work)), thread_study.LIMIT
                ),
                "changed clamp evidence",
            )


def run(source, output, *, replay=False):
    recipes.private(source)
    parent = loads(critic._artifact(source, "summary.json"))
    require(key(parent) == PARENT, "wrong flange review")
    require(
        not any(
            output.resolve().is_relative_to(d) for d in (ROOT, source.parent.resolve())
        ),
        "new external output required",
    )
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("new output required")
    pairs = {
        name: (case, coupling_pilot.LOADS[int(name[:2]) % 4])
        for name, case in parent["cases"].items()
    }
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        summary = upgrade(source, work, pairs, clamp.Policy())
        rows = summary["cases"]
        summary["parent_id"] = PARENT
        summary["paired"] = [
            i
            for i in parent["paired"]
            if all(
                rows[f"{i:02}-{s}"]["status"] == "screen_pass"
                for s in ("nominal", "short")
            )
        ]
        summary["friction_pairs"] = {
            str(mu): [
                i
                for i in parent["paired"]
                if all(
                    rows[f"{i:02}-{s}"]["sensitivity"][str(mu)]["status"] == "feasible"
                    for s in ("nominal", "short")
                )
            ]
            for mu in FRICTION
        }
        publish(work, output, summary, replay)
    return {
        "study_id": key(summary),
        "paired": summary["paired"],
        "friction_counts": {k: len(v) for k, v in summary["friction_pairs"].items()},
        "stations": sum(r["stations"] for r in rows.values()),
        "settings": len(rows),
        "replayed": replay,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
