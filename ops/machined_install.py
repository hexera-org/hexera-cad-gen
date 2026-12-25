"""Finish resized smooth stock, replace hardware and publish threaded output."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import (
    attachment,
    clamp,
    critic,
    face_drive,
    lug_finish,
    recipes,
    thread,
)
from data_gen.isolation import ROOT
from data_gen.strict import key

from . import face_drive_study, flange_review, thread_study
from .strength_study import read
from .vehicle_checks import require


def finish(joint, source, rows, *, size_delta=0):
    d = joint["hardware_recipe"]["dimensions"]
    p = face_drive.Profile.read(d)
    require(p and p.height == 3.4, "unexpected machining profile")
    points = face_drive.centers(
        2 * d["pitch_radius"], d["holes"], d["phase"], shift=p.shift
    )
    request = {
        "sha256": attachment.digest(source),
        "signatures": rows,
        "centers": points,
    }
    if size_delta:
        require(0 < abs(size_delta) <= 0.005, "unsupported size corner")
        request.update(size_delta_mm=size_delta, radius=p.radius, gap=p.gap)
    with TemporaryDirectory() as tmp:
        stage = Path(tmp)
        (stage / "source.step").write_bytes(source)
        record = thread._worker(stage, "cad.lug_finish_worker", request, "finish.json")
        raw = critic._artifact(stage, "assembly.step", thread_study.LIMIT)
    revised = record["signatures"]
    require(
        record["sha256"] == attachment.digest(raw) and revised.keys() == rows.keys(),
        "unbound finished stack",
    )
    for part in rows:
        pocket = part == "plate"
        change = 0
        if part in ("plate", "hub"):
            original = p.radius + (p.gap if pocket else 0)
            r = original + (-size_delta if pocket else size_delta)
            change = 2 * lug_finish.delta(r, pocket) + math.tau * (
                r**2 - original**2
            ) * (-3.8 if pocket else 3.4)
        if part == "hub":
            # Splitting the seat changes integration of distant cross bores.
            # Check each isolated projection and the full-body roundtrip.
            target = math.pi * p.radius**2 * p.height + change / 2
            require(
                len(record["lug_volumes_mm3"]) == 2
                and all(
                    math.isclose(v, target, abs_tol=1e-5)
                    for v in record["lug_volumes_mm3"]
                )
                and math.isclose(
                    revised[part][0], rows[part][0] + change, rel_tol=1e-7
                ),
                "unexpected lug volume",
            )
        else:
            require(
                math.isclose(revised[part][0] - rows[part][0], change, abs_tol=1e-5),
                f"unexpected finish volume: {part}",
            )
        if part not in ("plate", "hub"):
            require(
                math.dist(revised[part][1:4], rows[part][1:4]) < 1e-5
                and math.dist(revised[part][4:], rows[part][4:]) < 1e-4,
                "changed retained part",
            )
    return raw, revised


def run(stock, output, expected, *, replay=False):
    recipes.private(stock)
    require(
        not any(output.resolve().is_relative_to(p.resolve()) for p in (ROOT, stock)),
        "use separate output",
    )
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("new installation directory required")
    parent = read(stock)
    require(
        key(parent) == expected
        and parent["schema"] == "face-machining-stock/1"
        and parent["parent"] == face_drive_study.PARENT
        and len(parent["cases"]) == 32,
        "unexpected stock study",
    )
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        dest = work / "threaded"
        dest.mkdir(mode=0o700)
        jobs = {}
        masters = {}
        for name, case in parent["cases"].items():
            folder = name + "-installed"
            joint = read(stock / folder, "joint.json")
            require(
                case["status"] == "pass"
                and not case["failures"]
                and key(joint) == case["joint"]["joint_id"],
                "unverified sharp stock",
            )
            pair = clamp.pair_for(joint)
            if pair not in masters:
                path = dest / f"pair-{len(masters)}"
                report = thread.run(path, pair)
                allowance = pair.clearance(radial_error=0.015, lead_error=0.01)
                require(
                    min(
                        allowance["radial_interlock_mm"], allowance["distance_lower_mm"]
                    )
                    > 0,
                    "unverified hardware",
                )
                masters[pair] = (
                    {
                        k: critic._artifact(path, k + ".step", thread_study.LIMIT)
                        for k in thread.MEMBERS
                    },
                    {"folder": path.name, "pair": report, "adjusted": allowance},
                )
            jobs[name] = (folder, case["joint"], pair)

        def build(name):
            folder, record, pair = jobs[name]
            raw, reference = masters[pair]
            result = thread_study.install(
                stock,
                dest,
                folder,
                record,
                pair,
                raw,
                check_interlock=True,
                finish=finish,
            )
            return {**result, "master": reference["folder"]}

        with ThreadPoolExecutor(max_workers=4) as pool:
            cases = dict(zip(jobs, pool.map(build, jobs), strict=True))
        summary = {
            "schema": "face-machining/1",
            "stock_id": expected,
            "cases": cases,
            "masters": [v[1] for v in masters.values()],
            "authorship": "deterministic alternatives, not Astra scores",
            "release": "HOLD",
            "manufacturing_qualified": False,
        }
        flange_review.publish(work, output, summary, replay)
    return {"study_id": key(summary), "replayed": replay}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("expected")
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
