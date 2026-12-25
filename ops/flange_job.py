"""Build a local flange revision without any campaign files or inference calls."""

from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import (
    attachment,
    clamp,
    critic,
    face_drive,
    face_tolerance,
    fastener,
    flange_joint,
    joint_strength,
    lug_contact,
    lug_couple,
    plate_sheet,
    recipes,
)
from data_gen.strict import key, loads

from . import clamp_study, flange_review
from .vehicle_checks import require


def run(
    output,
    spec,
    edit,
    *,
    replay=False,
    policy=None,
    strength=None,
    deep=False,
    extended=False,
    lugs=False,
    relieved=False,
    tolerant=False,
):
    fields = ("shaft_mm", "torque_nm", "axial_n", "bolt_circle_mm")
    require(
        isinstance(spec, dict) and set(spec) == {*fields, "dimensions"},
        "invalid coupling spec",
    )
    load = tuple(spec[k] for k in fields)
    dims = flange_joint.revise(spec["dimensions"], edit, load[0], load[3])
    require(
        type(deep) is bool and (not deep or strength is not None),
        "deep stack requires strength screen",
    )
    if strength is not None:
        require(
            policy is not None
            and isinstance(strength, dict)
            and strength.keys() == joint_strength.Policy.__annotations__.keys(),
            "expected explicit strength and clamp policies",
        )
        strength = joint_strength.Policy(**strength)
    require(type(extended) is bool, "invalid grip option")
    require(
        type(relieved) is bool and (not relieved or (lugs and deep)),
        "relieved rings require deep face drive",
    )
    hardware = flange_joint.hardware(
        dims, edit, load[0], load[3], deep=deep, extended=extended, relieved=relieved
    )
    require(
        type(lugs) is bool and (not lugs or strength is not None),
        "face drive requires strength screen",
    )
    require(
        type(tolerant) is bool and (not tolerant or relieved),
        "25 um sizing requires relieved rings",
    )
    if policy is not None:
        require(
            isinstance(policy, dict) and policy.keys() == vars(clamp.Policy()).keys(),
            "expected explicit clamp policy",
        )
        policy = clamp.Policy(**policy)
    profile = None
    if tolerant:
        p, s, recipe = hardware
        profile, selection = face_tolerance.select(
            p,
            s,
            dims["flange"],
            recipe["dimensions"]["plate_inner"],
            fastener.plan(p, s)["min_radial_mm"],
            load[1],
            policy.factor,
        )
    if lugs:
        face_drive.features(hardware[-1], "plate", relieved=relieved, profile=profile)
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("new output required")
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        install = flange_review.library(work, [hardware[-1]])
        cases = {
            name: flange_review.trial(
                work, name, load, dims, edit, hardware, delta, install, lugs=lugs
            )
            for name, delta in [("nominal", 0), ("short", -2)]
        }
        for label, case in cases.items():
            if "joint" not in case:
                continue
            folder = work / (label + "-installed")
            joint = loads(critic._artifact(folder, "joint.json"))
            require(key(joint) == case["joint"]["joint_id"], "unbound sheet source")
            for name, raw in [
                ("plate.svg", plate_sheet.render(joint)),
                ("parts.csv", plate_sheet.bom(joint)),
            ]:
                (folder / name).write_bytes(raw)
                case["joint"][name] = attachment.digest(raw)
        status = (
            "screen_pass"
            if all(v["status"] == "pass" for v in cases.values())
            else "blocked"
        )
        summary = {
            "schema": "flange-job/1",
            "status": status,
            "spec": spec,
            "edit": edit,
            "cases": cases,
            "stack": fastener.plan(*hardware[:2]),
            "release": "HOLD",
            "manufacturing_qualified": False,
            "unverified": [
                "thread fit and preload",
                "flange strength and slip",
                "keeper forming and vibration",
                "fatigue",
                "production tolerances",
                "physical tests",
            ],
        }
        if policy is not None:
            dest = work / "threaded"
            dest.mkdir(mode=0o700)
            analysis = clamp_study.upgrade(
                work,
                dest,
                {name: (case, load) for name, case in cases.items()},
                policy,
                check_face=True,
                strength=strength,
                lugs=lugs,
            )
            for name, result in analysis["cases"].items():
                case = cases[name]
                case["clamp"] = {
                    k: result[k]
                    for k in (
                        "status",
                        "window",
                        "face_pressure",
                        "strength",
                        "face_drive",
                        "combined_25um",
                        "friction_only_failures",
                        "assembly_sha256",
                        "master",
                    )
                    if k in result
                }
                case["failures"] = result["failures"]
                if result["status"] != "screen_pass":
                    summary["status"] = "blocked"
                    if case["status"] == "pass":
                        case["status"] = "reject"
            (dest / "summary.json").write_bytes(attachment.encode(analysis))
            summary["threaded_id"] = key(analysis)
            summary["unverified"][0] = (
                "standard thread fit, stripping and achieved preload"
            )
            summary["unverified"][1] = (
                "flange deformation and actual friction distribution"
            )
            if strength is not None:
                summary["deep_stack"] = deep
                if lugs:
                    summary["torque_path"] = (
                        "integral lugs after clearance take-up; no friction credit"
                    )
                    summary["unverified"].append(
                        "lug root fatigue, local contact, alignment and impact on reversal"
                    )
                    rows = [
                        v["face_drive"]["retention"]
                        for v in analysis["cases"].values()
                        if "face_drive" in v
                    ]
                    if tolerant:
                        summary["tolerance_search"] = selection
                        summary["target_relative_position_um"] = 25
                        if len(rows) == 2:
                            couple = lug_couple.sweep(
                                load[3] / 2 - profile.shift,
                                load[1],
                                policy.factor,
                                summary["stack"]["min_radial_mm"],
                                profile.shift,
                                profile=profile,
                            )
                            summary["free_plate"] = couple
                            for label, row in analysis["cases"].items():
                                name = label + "-installed"
                                joint = loads(
                                    critic._artifact(work / name, "joint.json")
                                )
                                offset = face_drive.inspect(
                                    dest / name,
                                    joint,
                                    row["assembly_sha256"],
                                    offset_controls=True,
                                )
                                cases[label]["clamp"]["offset_controls"] = offset[
                                    "measured"
                                ]["displaced"]
                                if not face_tolerance.balanced(
                                    couple, row["combined_25um"]["loads"]
                                ):
                                    summary["status"] = "blocked"
                                    cases[label]["status"] = "reject"
                                    cases[label]["failures"] = [
                                        *cases[label]["failures"],
                                        "free_plate",
                                    ]
                    elif relieved:
                        shift = hardware[-1]["dimensions"]["lug_inset"]
                        summary["contact_sensitivity"] = [
                            lug_contact.challenge(
                                load[3] / 2 - shift,
                                load[1],
                                policy.factor,
                                summary["stack"]["min_radial_mm"],
                                stiffness=k,
                                shift=shift,
                            )
                            for k in (4375, 8750, 17500)
                        ]
                        if any(v["failures"] for v in summary["contact_sensitivity"]):
                            summary["status"] = "blocked"
                    if len(rows) == 2:
                        width = min(v["maximum_target_per_bolt_n"] for v in rows) - max(
                            v["minimum_target_per_bolt_n"] for v in rows
                        )
                        summary["common_retention_width_n"] = width
                        if width < 0:
                            summary["status"] = "blocked"
                if extended:
                    summary["extended_grip"] = True
                summary["unverified"][0] = (
                    "actual thread strength, stiffness, fit, settlement and preload"
                )
        flange_review.publish(work, output, summary, replay)
    return {
        **summary,
        "cases": {
            name: {
                k: v[k]
                for k in ("status", "stage", "failures", "joint", "clamp")
                if k in v
            }
            for name, v in cases.items()
        },
        "screen_id": key(summary),
        "replayed": replay,
    }


def repair(output, spec, edit, *, policy, replay=False):
    """Keep the submitted design and every trial. Stop at the first verified pair."""
    require(isinstance(policy, dict), "explicit policy required")
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("new repair directory required")
    with TemporaryDirectory(dir=output.parent) as tmp:
        root = output if replay else Path(tmp)

        def build(name, revision):
            result = run(root / name, spec, revision, policy=policy, replay=replay)
            # Invocation metadata is not part of the recorded design.
            result.pop("replayed")
            return result

        original = build("submitted", edit)
        options = []
        selected = "submitted" if original["status"] == "screen_pass" else None
        trials = {"submitted": original}
        failures = {f for row in original["cases"].values() for f in row["failures"]}
        if failures and failures <= {"preload_window", "face_preload_window"}:
            analysis = loads(
                critic._artifact(root / "submitted" / "threaded", "summary.json")
            )
            require(key(analysis) == original["threaded_id"], "changed sizing source")
            proposals = clamp.size_pattern(
                analysis["cases"]["nominal"]["inputs"], clamp.Policy(**policy)
            )
            for candidate in proposals["trials"]:
                options.append(candidate)
                if candidate["window"]["status"] != "feasible":
                    continue
                revision = {**edit, **{k: candidate[k] for k in ("holes", "phase")}}
                name = f"engineering-{revision['holes']}"
                trials[name] = build(name, revision)
                if trials[name]["status"] == "screen_pass":
                    selected = name
                    break
        report = {
            "schema": "local-clamp-repair/1",
            "selected": selected,
            "options": options,
            "status": "screen_pass" if selected else "blocked",
            "trials": trials,
            "release": "HOLD",
            "manufacturing_qualified": False,
        }
        raw = attachment.encode(report)
        if replay:
            require(
                critic._artifact(root, "repair.json") == raw,
                "changed repair selection",
            )
        else:
            (root / "repair.json").write_bytes(raw)
            root.rename(output)
    return {
        **report,
        "trials": {
            k: {"edit": v["edit"], "status": v["status"], "screen_id": v["screen_id"]}
            for k, v in trials.items()
        },
        "replayed": replay,
    }
