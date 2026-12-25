"""Offline positive flange drive revisions of the selected strength assemblies."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import (
    attachment,
    clamp,
    coupling,
    critic,
    face_drive,
    face_tolerance,
    fastener,
    flange_joint,
    flank_contact,
    joint_strength,
    plate_sheet,
    recipes,
)
from data_gen.isolation import ROOT
from data_gen.strict import key

from . import clamp_study, coupling_pilot, flange_review, grip_study
from .strength_study import read
from .vehicle_checks import require

PARENT = "45f1b6171a4ed65c67b091660f7630bb8cf793ecfe69c0eee1fe9093c11d8f03"


def inputs(source, *, relieved=False, tolerant=False, selector=face_tolerance.select):
    parent = read(source, "review.json")
    require(key(parent) == PARENT, "unexpected strength review")
    for i in parent["paired"]:
        design = parent["designs"][i]
        load = coupling_pilot.LOADS[int(i) % 4]
        root = source / design["stage"]
        if design["stage"] != "study":
            root = root / i
        smooth = read(root)
        analysis = read(root / "threaded")
        require(key(analysis) == smooth["threaded_id"], "unbound thread source")
        for label, setting in design["settings"].items():
            name = setting["name"]
            record = analysis["cases"][name]
            joint = read(root / (name + "-installed"), "joint.json")
            product = read(root / name, "product.json")
            recipe = read(root / name, "recipe.json")
            require(
                key(joint) == setting["joint_id"] == record["source_id"]
                and key(product) == joint["source_id"]
                and key(recipe) == product["recipe_id"]
                and record["assembly_sha256"] == setting["assembly_sha256"],
                "changed source assembly",
            )
            for part in ("shaft", "pin", "keeper", "hub"):
                require(
                    attachment.digest(
                        critic._artifact(root / name, part + "/model.step")
                    )
                    == product["members"][part]["step_sha256"],
                    "changed drive part",
                )
            dims = {k: recipe["dimensions"][k] for k in coupling.FIELDS}
            d = joint["hardware_recipe"]["dimensions"]
            edit = {k: dims[k] for k in ("flange", "thick", "holes")}
            edit.update(plate=d["plate"], phase=d["phase"])
            hardware = flange_joint.hardware(
                dims, edit, load[0], load[3], deep=True, extended=d["length"] == 30
            )
            require(
                key(hardware[-1]) == key(joint["hardware_recipe"]),
                "changed mounting stack",
            )
            if tolerant:
                if not relieved:
                    raise ValueError("25 um sizing requires relieved rings")
                dims = {**dims, "flange": load[3] + 16}
                edit = {**edit, "flange": dims["flange"]}
            if relieved:
                hardware = flange_joint.hardware(
                    dims,
                    edit,
                    load[0],
                    load[3],
                    deep=True,
                    extended=d["length"] == 30,
                    relieved=True,
                )
            profile = None
            if tolerant:
                p, s, recipe = hardware
                profile, _ = selector(
                    p,
                    s,
                    dims["flange"],
                    recipe["dimensions"]["plate_inner"],
                    fastener.plan(p, s)["min_radial_mm"],
                    load[1],
                    1.5,
                )
            face_drive.features(
                hardware[-1], "plate", relieved=relieved, profile=profile
            )
            yield (
                i + "-" + label,
                root,
                name,
                record,
                (load, dims, edit, hardware, product),
            )


def run(source, output, *, replay=False, relieved=False, tolerant=False):
    recipes.private(source)
    require(
        not any(output.resolve().is_relative_to(p.resolve()) for p in (ROOT, source)),
        "separate external output required",
    )
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("new face drive study required")
    policy = clamp.Policy(**read(ROOT / "examples", "low-friction.json"))
    adverse = joint_strength.Policy(**read(ROOT / "examples", "joint-adverse.json"))
    base = joint_strength.Policy(**read(ROOT / "examples", "joint-strength.json"))
    jobs = {}
    parent = read(source, "review.json")
    for label, root, name, record, args in inputs(
        source, relieved=relieved, tolerant=tolerant
    ):
        jobs[label] = args
        # Bind the original threaded STEP and repeat the prior adverse calculation.
        rating = grip_study.rate(root, name, record, args[0], adverse)
        i, setting = label.split("-")
        require(
            rating == parent["designs"][i]["ratings"][setting + "-adverse"],
            "changed prior rating",
        )
    require(len(jobs) == 32, "incomplete study")
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        install = flange_review.library(work, [args[3][-1] for args in jobs.values()])

        def build(label):
            load, dims, edit, hardware, original = jobs[label]
            row = flange_review.trial(
                work,
                label,
                load,
                dims,
                edit,
                hardware,
                -2 if label.endswith("short") else 0,
                install,
                original,
                lugs=True,
            )
            if "joint" in row:
                folder = work / (label + "-installed")
                joint = read(folder, "joint.json")
                require(key(joint) == row["joint"]["joint_id"], "unbound drawing")
                (folder / "plate.svg").write_bytes(plate_sheet.render(joint))
                (folder / "parts.csv").write_bytes(plate_sheet.bom(joint))
            return row

        with ThreadPoolExecutor(max_workers=3) as pool:
            cases = dict(zip(jobs, pool.map(build, jobs), strict=True))
        dest = work / "threaded"
        dest.mkdir(mode=0o700)
        threaded = clamp_study.upgrade(
            work,
            dest,
            {k: (v, jobs[k][0]) for k, v in cases.items()},
            policy,
            check_face=True,
            strength=adverse,
            lugs=True,
        )
        (dest / "summary.json").write_bytes(attachment.encode(threaded))
        rows = threaded["cases"]
        checks = {}
        for name, row in rows.items():
            if "face_drive" not in row:
                continue
            folder = name + "-installed"
            joint = read(work / folder, "joint.json")
            installed = read(dest / folder, "installation.json")
            load = jobs[name][0]
            require(
                key(installed) == row["installation_id"]
                and key(joint) == row["source_id"],
                "changed installation",
            )
            contact = flank_contact.check(dest / folder, joint, row["assembly_sha256"])
            rating = joint_strength.screen(
                joint, installed, load[1], load[2], policy, base
            )
            checks[name] = {
                "contact": contact,
                "base_retention": joint_strength.retention(rating, row["window"]),
            }
        paired = []
        widths = {}
        for i in range(16):
            names = [f"{i:02}-{label}" for label in ("nominal", "short")]
            if not all(rows[k]["status"] == "screen_pass" for k in names):
                continue
            windows = [
                v
                for k in names
                for v in (
                    checks[k]["base_retention"],
                    rows[k]["face_drive"]["retention"],
                )
            ]
            width = min(w["maximum_target_per_bolt_n"] for w in windows) - max(
                w["minimum_target_per_bolt_n"] for w in windows
            )
            widths[f"{i:02}"] = width
            if width >= 0:
                paired.append(i)
        summary = {
            "schema": "face-drive-25um/1"
            if tolerant
            else "face-drive-relieved/1"
            if relieved
            else "face-drive/1",
            "parent": PARENT,
            "cases": cases,
            "checks": checks,
            "threaded_id": key(threaded),
            "widths_n": widths,
            "paired": paired,
            "authorship": "deterministic alternatives, not Astra scores",
            "release": "HOLD",
            "manufacturing_qualified": False,
        }
        flange_review.publish(work, output, summary, replay)
    return {
        "study_id": key(summary),
        "paired": paired,
        "installed": len(checks),
        "stations": sum(v.get("stations", 0) for v in rows.values()),
        "replayed": replay,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--replay", action="store_true")
    parser.add_argument(
        "--tolerant",
        action="store_true",
        help="size the lugs at 25 um and use the maximum permitted flange OD; requires --relieved",
    )
    parser.add_argument(
        "--relieved",
        action="store_true",
        help="test custom 4.4 ID bearing rings and revised small-flange lug arm",
    )
    print(json.dumps(run(**vars(parser.parse_args()))))
