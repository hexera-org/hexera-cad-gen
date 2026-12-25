"""Unranked face-pressure and keeper alternatives after the frozen six-bolt study."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, clamp, coupling, critic, face_friction, recipes
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import clamp_repair, clamp_study, coupling_pilot, flange_job, keeper_margin
from .vehicle_checks import require

REPAIR = "0df908a86e2b836fba118f2d52a67cd3a7505ba49b991fe9c864b69d007893e3"


def candidate(dims, load, failures, play):
    """Preserve fit and head. A new transverse bore requires remaking the shaft."""
    require(
        failures
        and set(failures) <= {"keeper:-1", "keeper_play", "face_preload_window"},
        "outside revision scope",
    )
    revised = dict(dims)
    if any(f.startswith("keeper") for f in failures):
        revised["pin"] -= 1
        limit = keeper_margin.onset(
            revised["hub"], revised["pin"] + 2 * revised["drill"]
        )
        require(
            0 < play
            and limit + play < coupling_pilot.plan()["controls"]["pin_walk_mm"],
            "insufficient keeper engagement",
        )
    for delta in (0, -2):
        require(
            not coupling.screen(revised, load, delta)["failures"], "unsafe sizing proxy"
        )
    return revised


def plan(source, baseline, repair):
    parent, before, first, threaded = [
        loads(critic._artifact(folder, "summary.json"))
        for folder in (source, baseline, repair, repair / "threaded")
    ]
    require(
        key(parent) == clamp_study.PARENT
        and key(before) == clamp_repair.BASE
        and key(first) == REPAIR
        and key(threaded) == first["threaded_id"],
        "changed study",
    )
    checks, jobs = {}, {}
    for name in before["cases"]:
        index = name.split("-")[0]
        load = coupling_pilot.LOADS[int(index) % 4]
        history = {}
        for path, study, screen in [
            (source, parent, before),
            (repair, first, threaded),
        ]:
            if name not in screen["cases"]:
                continue
            case = study["cases"][name]
            record = screen["cases"][name]
            _, dims, edit, joint = clamp_repair.reference(path, name, case, record)
            face = face_friction.compare(joint, record, clamp.Policy())
            failures = list(record["failures"])
            if face["window"]["status"] != "feasible":
                failures.append("face_preload_window")
            history["baseline" if path == source else "six_bolt"] = {
                "face_pressure": face,
                "failures": failures,
                "source_id": record["source_id"],
            }
        checks[name] = history
        if not failures:
            continue
        revised = candidate(
            dims, load, failures, case["drive"]["interfaces"]["wire_radial_mm"]
        )
        spec = dict(
            zip(
                ("shaft_mm", "torque_nm", "axial_n", "bolt_circle_mm"),
                load,
                strict=True,
            )
        )
        spec["dimensions"] = revised
        # Reuse the symmetric six-hole fixture, not a claim of minimum bolt count.
        proposal = (spec, {**edit, "holes": 6, "phase": 30})
        require(
            jobs.setdefault(index, proposal) == proposal,
            "inconsistent height revisions",
        )
    return checks, jobs


def run(source, baseline, repair, output, *, replay=False):
    for folder in (source, baseline, repair):
        recipes.private(folder)
    require(
        not any(
            output.resolve().is_relative_to(p.resolve())
            for p in (ROOT, source.parent, baseline, repair)
        ),
        "use separate output",
    )
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("new revision folder required")
    checks, jobs = plan(source, baseline, repair)
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = output if replay else Path(tmp)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = {
                i: pool.submit(
                    flange_job.run,
                    work / i,
                    *args,
                    policy=vars(clamp.Policy()),
                    replay=replay,
                )
                for i, args in jobs.items()
            }
        rows = {i: job.result() for i, job in futures.items()}
        summary = {
            "schema": "clamp-revision/1",
            "parent": REPAIR,
            "checks": checks,
            "authorship": "deterministic engineering alternatives; not Astra submissions",
            "screens": {i: row["screen_id"] for i, row in rows.items()},
            "paired": [i for i, row in rows.items() if row["status"] == "screen_pass"],
            "manufacturing_qualified": False,
            "release": "HOLD",
        }
        raw = attachment.encode(summary)
        if replay:
            require(critic._artifact(work, "summary.json") == raw, "changed revisions")
        else:
            (work / "summary.json").write_bytes(raw)
            work.rename(output)
    return {
        "revision_id": key(summary),
        "paired": summary["paired"],
        "attempted": list(rows),
        "replayed": replay,
    }


def stress(source, baseline, repair, output, *, expected):
    """Challenge one passing configuration per height, without changing the scores."""
    revision = loads(critic._artifact(output, "summary.json"))
    require(key(revision) == expected, "unexpected revision")
    checks, jobs = plan(source, baseline, repair)
    require(
        checks == revision["checks"] and jobs.keys() == revision["screens"].keys(),
        "changed revision inputs",
    )
    rows = {}
    for name, history in checks.items():
        index, label = name.split("-")
        load = coupling_pilot.LOADS[int(index) % 4]
        if index in jobs:
            folder, setting, screen_id = (
                output / index,
                label,
                revision["screens"][index],
            )
            stage = "revision"
        elif "six_bolt" in history:
            folder, setting, screen_id = repair, name, REPAIR
            stage = "six_bolt"
        else:
            folder, setting, screen_id = source, name, clamp_study.PARENT
            stage = "baseline"
        summary = loads(critic._artifact(folder, "summary.json"))
        require(key(summary) == screen_id, "changed drive screen")
        case = summary["cases"][setting]
        require(
            case["status"] == "pass" and not case["failures"],
            "expected a passing drive",
        )
        root = folder / setting
        dims = loads(critic._artifact(root, "recipe.json"))["dimensions"]
        check = keeper_margin.challenge(
            root,
            {**case["drive"], "product_id": case["product_id"]},
            {k: dims[k] for k in coupling.FIELDS},
            load,
            -2 if label == "short" else 0,
            phase=dims["phase"],
            extra_loss_mm=0.05,
        )
        rows[name] = {"stage": stage, **check}
    return {
        "revision_id": expected,
        "extra_loss_mm": 0.05,
        "cases": rows,
        "misses": [k for k, v in rows.items() if not v["meets_shift_control"]],
        "manufacturing_qualified": False,
        "release": "HOLD",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "baseline", "repair", "output"):
        parser.add_argument(name, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--replay", action="store_true")
    mode.add_argument("--stress", metavar="REVISION_ID")
    args = vars(parser.parse_args())
    expected = args.pop("stress")
    if expected is not None:
        del args["replay"]
        print(json.dumps(stress(**args, expected=expected), sort_keys=True))
    else:
        print(json.dumps(run(**args)))
