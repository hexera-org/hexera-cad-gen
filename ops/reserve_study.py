"""Build tight and loose radius corners on the pinned finished-drive designs."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, clamp, critic, recipes, thread
from data_gen.isolation import ROOT
from data_gen.strict import key

from . import flange_review, machined_install, thread_study
from .strength_study import read
from .vehicle_checks import require

REVIEW = "d00f9356405ec346dc0467ceddc976b5073a171aa759a2e8785bc8196b3be55b"
ALLOCATIONS = {27: 4, 30: 2}


def corners():
    for um, size in ALLOCATIONS.items():
        for sign, kind in ((1, "tight"), (-1, "loose")):
            yield f"{um}-{kind}", um, sign * size / 1000


def parents(source):
    recipes.private(source)
    review = read(source, "review.json")
    study = read(source / "study")
    stock = read(source / "stock")
    require(
        key(review) == REVIEW
        and key(study) == review["study_id"]
        and key(stock) == study["stock_id"]
        and review["paired"] == list(range(16)),
        "unverified machining source",
    )
    return review, study, stock


def run(source, output, *, replay=False):
    _, study, stock = parents(source)
    require(
        not any(output.resolve().is_relative_to(p.resolve()) for p in (source, ROOT)),
        "separate output required",
    )
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("new corner study required")
    masters = {}
    for row in study["masters"]:
        folder = source / "study/threaded" / row["folder"]
        pair = read(folder, "pair.json")
        require(key(pair) == row["pair"]["pair_id"], "changed thread master")
        raw = {
            k: critic._artifact(folder, k + ".step", thread_study.LIMIT)
            for k in thread.MEMBERS
        }
        require(
            all(attachment.digest(v) == pair["exports"][k] for k, v in raw.items()),
            "changed hardware",
        )
        masters[row["folder"]] = (pair["dimensions"], raw)
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        dest = work / "threaded"
        dest.mkdir(mode=0o700)
        jobs = {}
        for name, record in study["cases"].items():
            label = name + "-installed"
            joint = read(source / "stock" / label, "joint.json")
            pair = clamp.pair_for(joint)
            dims, raw = masters[record["master"]]
            require(
                key(joint) == record["source_id"] and asdict(pair) == dims,
                "changed stack",
            )
            for corner, um, delta in corners():
                (dest / corner).mkdir(mode=0o700, exist_ok=True)
                jobs[name + "/" + corner] = (
                    label,
                    stock["cases"][name]["joint"],
                    pair,
                    raw,
                    corner,
                    um,
                    delta,
                )

        def build(job):
            label, record, pair, raw, corner, um, delta = jobs[job]
            data = thread_study.install(
                source / "stock",
                dest / corner,
                label,
                record,
                pair,
                raw,
                check_interlock=True,
                finish=partial(machined_install.finish, size_delta=delta),
            )
            return {**data, "offset_um": um, "size_delta_mm": delta}

        with ThreadPoolExecutor(max_workers=5) as pool:
            cases = dict(zip(jobs, pool.map(build, jobs), strict=True))
        summary = {
            "schema": "face-reserve/1",
            "parent": REVIEW,
            "cases": cases,
            "release": "HOLD",
            "manufacturing_qualified": False,
        }
        flange_review.publish(work, output, summary, replay)
    return {"study_id": key(summary), "replayed": replay, "assemblies": len(cases)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
