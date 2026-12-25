"""Paired adverse-load check and separate low- and high-load alternatives."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, clamp, coupling, critic, joint_strength, recipes
from data_gen.isolation import ROOT
from data_gen.recheck import stable_step
from data_gen.strict import key

from . import flange_job, keeper_margin, strength_study, thread_study
from .strength_study import read
from .vehicle_checks import require


def challenge(root, case, label, load, dims, phase):
    return keeper_margin.challenge(
        root / label,
        {**case["drive"], "product_id": case["product_id"]},
        dims,
        load,
        -2 if label == "short" else 0,
        phase=phase,
        extra_loss_mm=0.05,
    )


def rate(root, name, record, load, policy):
    folder = name + "-installed"
    joint = read(root / folder, "joint.json")
    dest = root / "threaded" / folder
    installed = read(dest, "installation.json")
    require(
        key(joint) == record["source_id"]
        and key(installed) == record["installation_id"]
        and record == read(dest, "clamp.json")
        and installed["sha256"]
        == record["assembly_sha256"]
        == attachment.digest(
            critic._artifact(dest, "assembly.step", thread_study.LIMIT)
        ),
        "changed joint evidence",
    )
    return joint_strength.screen(
        joint, installed, load[1], load[2], clamp.Policy(), policy
    )


def run(flange, previous, study, output, *, expected, replay=False, light=False):
    for folder in (flange, previous, study):
        recipes.private(folder)
    require(
        not any(
            output.resolve().is_relative_to(p.resolve())
            for p in (ROOT, flange.parent, previous, study)
        ),
        "use separate output",
    )
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("new grip study required")
    summary = read(study)
    threaded = read(study / "threaded")
    require(
        key(summary) == expected
        and summary["parent"] == strength_study.BARREL
        and key(threaded) == summary["threaded_id"],
        "unexpected strength study",
    )
    policy = joint_strength.Policy(**read(ROOT / "examples", "joint-adverse.json"))
    before, jobs = {}, {}
    for name, _, _, dims, edit, joint, installed, load in strength_study.sources(
        flange, previous
    ):
        i = name.split("-")[0]
        if int(i) in summary["unchanged"]:
            rating = joint_strength.screen(
                joint, installed, load[1], load[2], clamp.Policy(), policy
            )
        else:
            require(int(i) in summary["repaired"], "missing nominal pass")
            rating = rate(study, name, threaded["cases"][name], load, policy)
        before[name] = rating
        if load[1] == (2.4 if light else 14) and rating["status"] == "blocked":
            args = (dims, edit if light else {**edit, "flange": 66}, load)
            require(jobs.setdefault(i, args) == args, "different paired grip inputs")
    require(len(before) == 32 and len(jobs) == 4, "unexpected population")

    def build(i):
        dims, edit, load = jobs[i]
        spec = {
            "shaft_mm": load[0],
            "torque_nm": load[1],
            "axial_n": load[2],
            "bolt_circle_mm": load[3],
            "dimensions": dims,
        }
        # Rebuild into a separate tree even on replay, then compare the
        # published evidence. Keep generated and saved files disjoint.
        folder = work / i
        result = flange_job.run(
            folder,
            spec,
            edit,
            policy=vars(clamp.Policy()),
            strength=vars(policy),
            deep=True,
            extended=not light,
            replay=False,
        )
        screen = read(folder)
        analysis = read(folder / "threaded")
        require(
            key(screen) == result["screen_id"]
            and key(analysis) == screen["threaded_id"],
            "changed grip screen",
        )
        checks = {}
        for label, case in screen["cases"].items():
            if case["status"] != "pass":
                continue
            recipe = read(folder / label, "recipe.json")
            actual = {k: recipe["dimensions"][k] for k in coupling.FIELDS}
            require(
                actual == {**dims, "flange": edit["flange"]},
                "changed protected dimensions",
            )
            record = analysis["cases"][label]
            require(
                rate(folder, label, record, load, policy) == record["strength"],
                "inconsistent grip calculation",
            )
            check = challenge(folder, case, label, load, actual, edit["phase"])
            checks[label] = check
        return {
            "id": key(screen),
            "checks": checks,
            "paired": screen["status"] == "screen_pass"
            and len(checks) == 2
            and all(v["meets_shift_control"] for v in checks.values()),
        }

    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        with ThreadPoolExecutor(max_workers=2) as pool:
            rows = dict(zip(jobs, pool.map(build, jobs), strict=True))
        unchanged = [
            i
            for i in range(16)
            if all(
                before[f"{i:02}-{s}"]["status"] == "feasible"
                for s in ("nominal", "short")
            )
        ]
        repaired = [int(i) for i, r in rows.items() if r["paired"]]
        report = {
            "schema": "light-strength/1" if light else "grip-study/1",
            "parent": expected,
            "before": before,
            "designs": rows,
            "unchanged": unchanged,
            "repaired": repaired,
            "authorship": "offline engineering alternatives, not Astra submissions",
            "manufacturing_qualified": False,
            "release": "HOLD",
        }
        raw = attachment.encode(report)
        if replay:
            for i in jobs:
                compare(work / i, output / i)
            require(
                critic._artifact(output, "summary.json") == raw, "changed grip report"
            )
        else:
            (work / "summary.json").write_bytes(raw)
            work.rename(output)
    return {
        "study_id": key(report),
        "unchanged": unchanged,
        "repaired": repaired,
        "replayed": replay,
    }


def compare(generated, saved):
    """Compare published artifacts exactly; also check scratch STEP payloads."""
    recipes.private(saved)

    def files(root):
        return {
            p.relative_to(root)
            for p in root.rglob("*")
            if p.is_file() or p.is_symlink()
        }

    require(files(generated) == files(saved), "different grip artifact set")
    for path in sorted(generated.rglob("*")):
        if not path.is_file():
            continue
        name = str(path.relative_to(generated))
        before = critic._artifact(saved, name, thread_study.LIMIT)
        after = path.read_bytes()
        if path.name == "part.step":
            # The kernel's intermediate exports include the original clock.
            before, after = stable_step(before), stable_step(after)
        require(
            before == after,
            f"changed grip evidence: {saved.name}/{name} ({attachment.digest(before)} vs {attachment.digest(after)})",
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("flange", "previous", "study", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--expected", required=True)
    parser.add_argument(
        "--light",
        action="store_true",
        help="test the deep nut on the low-load adverse misses instead",
    )
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
