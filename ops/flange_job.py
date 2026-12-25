"""Build a local flange revision without any campaign files or inference calls."""

from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import (
    attachment,
    clamp,
    critic,
    fastener,
    flange_joint,
    plate_sheet,
    recipes,
)
from data_gen.strict import key, loads

from . import clamp_study, flange_review
from .vehicle_checks import require


def run(output, spec, edit, *, replay=False, policy=None):
    fields = ("shaft_mm", "torque_nm", "axial_n", "bolt_circle_mm")
    require(
        isinstance(spec, dict) and set(spec) == {*fields, "dimensions"},
        "invalid coupling spec",
    )
    load = tuple(spec[k] for k in fields)
    dims = flange_joint.revise(spec["dimensions"], edit, load[0], load[3])
    hardware = flange_joint.hardware(dims, edit, load[0], load[3])
    if policy is not None:
        require(
            isinstance(policy, dict) and policy.keys() == vars(clamp.Policy()).keys(),
            "expected explicit clamp policy",
        )
        policy = clamp.Policy(**policy)
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("new output required")
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        install = flange_review.library(work, [hardware[-1]])
        cases = {
            name: flange_review.trial(
                work, name, load, dims, edit, hardware, delta, install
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
                work, dest, {name: (case, load) for name, case in cases.items()}, policy
            )
            (dest / "summary.json").write_bytes(attachment.encode(analysis))
            summary["threaded_id"] = key(analysis)
            for name, result in analysis["cases"].items():
                case = cases[name]
                case["clamp"] = {
                    k: result[k]
                    for k in ("status", "window", "assembly_sha256", "master")
                    if k in result
                }
                case["failures"] = result["failures"]
                if result["status"] != "screen_pass":
                    summary["status"] = "blocked"
                    if case["status"] == "pass":
                        case["status"] = "reject"
            summary["unverified"][0] = (
                "standard thread fit, stripping and achieved preload"
            )
            summary["unverified"][1] = (
                "flange deformation and actual friction distribution"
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
