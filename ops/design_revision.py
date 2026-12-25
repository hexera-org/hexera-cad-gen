"""DR02: two unranked revisions of the pinned compact and high-load drives."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import clamp, critic, face_drive, flange_joint, recipes, thread
from data_gen.isolation import ROOT
from data_gen.strict import key

from . import (
    face_machining,
    flange_review,
    machined_install,
    reserve_study,
    thread_study,
)
from .strength_study import read
from .vehicle_checks import require

# Deliberately preserve the original 25 um position and +/-5 um size controls.
# The tighter size case is a separate process hypothesis, not a new default.
PROFILES = {
    "00": face_drive.Profile(3.4, 3.4, 0.040, -1.7),
    "03": face_drive.Profile(4.3, 3.4, 0.046, 0.5),
}
KEEPER_GAP = 0.30
SIZE = 0.002
CORNERS = {"nominal": 0, "tight": SIZE, "loose": -SIZE}


def revise(job, profile):
    load, dims, edit, previous, original = job
    hardware = flange_joint.hardware(
        dims,
        edit,
        load[0],
        load[3],
        deep=True,
        extended=previous[1].washer == 4.8,
        relieved=True,
    )
    require(hardware[:2] == previous[:2], "changed bolt stack")
    face_drive.features(hardware[-1], "plate", relieved=True, profile=profile)
    return load, dims, edit, hardware, original


def run(source, machining, output, *, replay=False):
    recipes.private(source)
    _, _, parent = reserve_study.parents(machining)
    require(
        not any(
            output.resolve().is_relative_to(p.resolve())
            for p in (source, machining, ROOT)
        ),
        "use separate output",
    )
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("fresh review directory required")
    old = face_machining.jobs(source)
    jobs = {
        f"{i}-{h}": revise(old[f"{i}-{h}"], p)
        for i, p in PROFILES.items()
        for h in ("nominal", "short")
    }

    def reference(name):
        joint = read(machining / "stock" / (name + "-installed"), "joint.json")
        require(
            key(joint) == parent["cases"][name]["joint"]["joint_id"],
            "wrong hardware parent",
        )
        return clamp.pair_for(joint)

    return build_jobs(output, jobs, reference, reserve_study.REVIEW, replay=replay)


def build_jobs(output, jobs, reference, parent_id, *, replay=False):
    """Shared CAD build for the frozen benchmark and standalone production inputs."""
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        dest = work / "threaded"
        for kind in CORNERS:
            (dest / kind).mkdir(mode=0o700, parents=True)
        install = flange_review.library(work, [job[3][-1] for job in jobs.values()])
        masters = {}
        for name in jobs:
            family = name[:2]
            if family not in masters:
                path = dest / f"pair-{family}"
                pair = reference(name)
                thread.run(path, pair)
                masters[family] = (
                    pair,
                    {
                        k: critic._artifact(path, k + ".step", thread_study.LIMIT)
                        for k in thread.MEMBERS
                    },
                )

        def build(name):
            load, dims, edit, hardware, original = jobs[name]
            row = flange_review.trial(
                work,
                name,
                load,
                dims,
                edit,
                hardware,
                -2 if name.endswith("short") else 0,
                install,
                lugs=True,
                keeper_gap=KEEPER_GAP,
            )
            require(
                row["status"] == "pass" and not row["failures"],
                f"unverified {name}: {row['failures']}",
            )
            label = name + "-installed"
            joint = read(work / label, "joint.json")
            pair, raw = masters[name[:2]]
            require(
                (
                    original is None
                    or joint["members"]["shaft"] == original["members"]["shaft"]
                )
                and pair == clamp.pair_for(joint),
                "changed shaft or thread",
            )

            def finish(joint, source, rows):
                result = machined_install.finish(joint, source, rows)
                (dest / "nominal" / (name + "-smooth.step")).write_bytes(result[0])
                return result

            corners = {}
            for kind, delta in CORNERS.items():
                fn = (
                    partial(machined_install.finish, size_delta=delta)
                    if delta
                    else finish
                )
                corners[kind] = thread_study.install(
                    work,
                    dest / kind,
                    label,
                    row["joint"],
                    pair,
                    raw,
                    check_interlock=True,
                    finish=fn,
                )
            return {"stock": row, "corners": corners, "load": list(load)}

        with ThreadPoolExecutor(max_workers=4) as pool:
            cases = dict(zip(jobs, pool.map(build, jobs), strict=True))
        summary = {
            "schema": "design-revision/2",
            "cases": cases,
            "parent": parent_id,
            "keeper_gap_mm": KEEPER_GAP,
            "corners_mm": CORNERS,
            "release": "HOLD",
            "manufacturing_qualified": False,
        }
        flange_review.publish(work, output, summary, replay)
    return {"study_id": key(summary), "replayed": replay, "release": "HOLD"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "machining", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
