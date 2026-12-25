"""Re-screen the frozen keeper survivors, then rebuild strength-only alternatives."""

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
    flange_joint,
    joint_strength,
    recipes,
)
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import (
    clamp_repair,
    clamp_study,
    coupling_pilot,
    flange_review,
    keeper_margin,
    keeper_revision,
    thread_study,
)
from .vehicle_checks import require

BARREL = "9a1a696a6d534e1157e490d03a3329550f6f24db7cc14e0c2970004629ac9aa2"


def read(folder, name="summary.json"):
    return loads(critic._artifact(folder, name))


def sources(flange, previous):
    """Resolve one previously accepted design per index through immutable reports."""
    barrel, revision, stress = (
        read(previous / "barrel"),
        read(previous / "revise"),
        read(previous, "stress.json"),
    )
    require(
        key(barrel) == BARREL
        and key(revision) == barrel["parent"] == keeper_revision.PARENT
        and key(stress) == barrel["stress_id"],
        "changed keeper studies",
    )
    for index in range(16):
        i = f"{index:02}"
        if i in barrel["paired"]:
            root = previous / "barrel" / i
            expected = barrel["designs"][i]["screen_id"]
            stage = "barrel"
        elif i in revision["paired"]:
            root = previous / "revise" / i
            expected = revision["screens"][i]
            stage = "revision"
        else:
            root = flange
            expected = clamp_study.PARENT
            stage = "baseline"
        path = previous / "screen" if stage == "baseline" else root / "threaded"
        smooth, threaded = read(root), read(path)
        require(
            key(smooth) == expected
            and key(threaded)
            == (clamp_repair.BASE if stage == "baseline" else smooth["threaded_id"]),
            "changed installed study",
        )
        for label in ("nominal", "short"):
            name = i + "-" + label
            setting = name if stage == "baseline" else label
            case, prior = smooth["cases"][setting], threaded["cases"][setting]
            extra = (
                barrel["designs"][i]["checks"][label]
                if stage == "barrel"
                else stress["cases"][name]
            )
            require(
                case["status"] == "pass"
                and prior["status"] == "screen_pass"
                and extra["meets_shift_control"]
                and extra["product_id"] == case["product_id"],
                "unverified source",
            )
            report, dims, edit, joint = clamp_repair.reference(
                root, setting, case, prior
            )
            folder = path / (setting + "-installed")
            installation = read(folder, "installation.json")
            require(
                key(installation) == prior["installation_id"]
                and read(folder, "clamp.json") == prior
                and attachment.digest(
                    critic._artifact(folder, "assembly.step", thread_study.LIMIT)
                )
                == prior["assembly_sha256"]
                == installation["sha256"],
                "changed thread evidence",
            )
            yield (
                name,
                stage,
                report,
                dims,
                edit,
                joint,
                installation,
                coupling_pilot.LOADS[index % 4],
            )


def sensitivity(joint, installation, load, policy):
    results = {}
    for name, changes in [
        ("nominal", {}),
        ("no_settlement", {"settlement_mm": 0}),
        ("extra_micron", {"settlement_mm": policy.settlement_mm + 0.001}),
        ("higher_peak", {"peak_factor": policy.peak_factor * 1.25}),
    ]:
        rating = joint_strength.screen(
            joint,
            installation,
            load[1],
            load[2],
            clamp.Policy(),
            replace(policy, **changes),
        )
        results[name] = rating["window_width_n"]
    return results


def run(flange, previous, output, *, replay=False):
    for folder in (flange, previous):
        recipes.private(folder)
    require(
        not any(
            output.resolve().is_relative_to(p.resolve())
            for p in (ROOT, flange.parent, previous)
        ),
        "use separate output",
    )
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("new strength directory required")
    policy = joint_strength.Policy(**read(ROOT / "examples", "joint-strength.json"))
    prior, jobs = {}, {}
    for name, stage, report, dims, edit, joint, installed, load in sources(
        flange, previous
    ):
        result = joint_strength.screen(
            joint, installed, load[1], load[2], clamp.Policy(), policy
        )
        prior[name] = {
            "stage": stage,
            "joint_id": key(joint),
            "assembly_sha256": installed["sha256"],
            "strength": result,
            "widths_n": sensitivity(joint, installed, load, policy),
        }
        if result["status"] == "feasible":
            continue
        # One predeclared alternative per failed setting. No retries or policy changes.
        if load[1] == 14:
            edit = {**edit, "flange": load[3] + 16}
        revised = flange_joint.revise(dims, edit, load[0], load[3])
        hardware = flange_joint.hardware(revised, edit, load[0], load[3], deep=True)
        jobs[name] = (load, revised, edit, hardware, report)
    require(
        len(prior) == 32
        and all(
            (k[:2] + "-nominal" in jobs) == (k[:2] + "-short" in jobs) for k in prior
        ),
        "incomplete paired selection",
    )
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        install = flange_review.library(work, [v[3][-1] for v in jobs.values()])

        def build(name):
            load, dims, edit, hardware, original = jobs[name]
            change = -2 if name.endswith("short") else 0
            case = flange_review.trial(
                work, name, load, dims, edit, hardware, change, install, original
            )
            if "drive" in case:
                extra = keeper_margin.challenge(
                    work / name,
                    {**case["drive"], "product_id": case["product_id"]},
                    dims,
                    load,
                    change,
                    phase=edit["phase"],
                    extra_loss_mm=0.05,
                )
                case["extra_loss"] = extra
                if not extra["meets_shift_control"]:
                    case["failures"].append("extra_loss")
                    case["status"] = "reject"
            return case

        with ThreadPoolExecutor(max_workers=3) as pool:
            cases = dict(zip(jobs, pool.map(build, jobs), strict=True))
        dest = work / "threaded"
        dest.mkdir(mode=0o700)
        threaded = clamp_study.upgrade(
            work,
            dest,
            {k: (v, jobs[k][0]) for k, v in cases.items()},
            clamp.Policy(),
            check_face=True,
            strength=policy,
        )
        (dest / "summary.json").write_bytes(attachment.encode(threaded))
        widths = {}
        for name, record in threaded["cases"].items():
            if "strength" not in record:
                continue
            folder = name + "-installed"
            joint = read(work / folder, "joint.json")
            installed = read(dest / folder, "installation.json")
            require(
                key(installed) == record["installation_id"]
                and key(joint) == record["source_id"],
                "changed strength source",
            )
            widths[name] = sensitivity(joint, installed, jobs[name][0], policy)
        original = [i for i in range(16) if f"{i:02}-nominal" not in jobs]
        repaired = [
            i
            for i in range(16)
            if i not in original
            and all(
                threaded["cases"][f"{i:02}-{s}"]["status"] == "screen_pass"
                for s in ("nominal", "short")
            )
        ]
        summary = {
            "schema": "joint-strength/1",
            "parent": BARREL,
            "before": prior,
            "cases": cases,
            "threaded_id": key(threaded),
            "widths_n": widths,
            "unchanged": original,
            "repaired": repaired,
            "authorship": "offline engineering alternatives, not Astra submissions",
            "release": "HOLD",
            "manufacturing_qualified": False,
        }
        flange_review.publish(work, output, summary, replay)
    return {
        "study_id": key(summary),
        "unchanged": original,
        "repaired": repaired,
        "rebuilt": len(cases),
        "replayed": replay,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("flange", "previous", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
