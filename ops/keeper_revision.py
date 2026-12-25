"""Separate barrel sizing experiment for high-load extra-play misses."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, clamp, coupling, critic, recipes
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import clamp_repair, clamp_revision, coupling_pilot, flange_job, keeper_margin
from .vehicle_checks import require

PARENT = "82ccaf2d8f474a157bdf8722a3b36a302e3ef29841f7a6e752aaa2557ab4d5cf"


def size(dims, load, play):
    """Maximize analytical keeper travel reserve subject to the static screens."""
    trials = []
    for hub in range(int(dims["hub"]) + 1, int(load[3]) - 9):
        revised = {**dims, "hub": hub}
        screens = [coupling.screen(revised, load, delta) for delta in (0, -2)]
        limit = keeper_margin.onset(hub, dims["pin"] + 2 * dims["drill"]) + play
        trials.append(
            {
                "hub": hub,
                "contact_mm": limit,
                "pin_combined_mpa": screens[0]["pin_combined_mpa"],
                "failures": sorted({f for s in screens for f in s["failures"]}),
            }
        )
    walk = coupling_pilot.plan()["controls"]["pin_walk_mm"]
    feasible = [r for r in trials if not r["failures"] and r["contact_mm"] < walk]
    require(feasible, "no barrel clears both screens")
    return min(feasible, key=lambda r: r["contact_mm"])["hub"], trials


def run(source, baseline, repair, revision, output, *, replay=False):
    for folder in (source, baseline, repair, revision):
        recipes.private(folder)
    require(
        not any(
            output.resolve().is_relative_to(p.resolve())
            for p in (ROOT, source.parent, baseline, repair, revision)
        ),
        "use separate output",
    )
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("new revision folder required")
    prior = clamp_revision.stress(source, baseline, repair, revision, expected=PARENT)
    indices = sorted({name.split("-")[0] for name in prior["misses"]})
    require(indices == ["03", "07", "11", "15"], "unexpected sensitivity result")
    load = coupling_pilot.LOADS[3]
    loss = prior["extra_loss_mm"]
    parent = loads(critic._artifact(revision, "summary.json"))
    require(key(parent) == PARENT, "changed revision")

    def build(index):
        name = index + "-nominal"
        row = prior["cases"][name]
        if row["stage"] == "revision":
            root, setting, expected = (
                revision / index,
                "nominal",
                parent["screens"][index],
            )
        else:
            root, setting, expected = repair, name, clamp_revision.REPAIR
        original = loads(critic._artifact(root, "summary.json"))
        threaded = loads(critic._artifact(root / "threaded", "summary.json"))
        require(
            key(original) == expected and key(threaded) == original["threaded_id"],
            "changed stack",
        )
        report, dims, edit, _ = clamp_repair.reference(
            root, setting, original["cases"][setting], threaded["cases"][setting]
        )
        require(key(report) == row["product_id"], "changed sizing source")
        play = row["pin_travel_with_wire_play_mm"] - row["centered_onset_mm"]
        hub, trials = size(dims, load, play)
        revised = {**dims, "hub": hub}
        spec = {
            "shaft_mm": load[0],
            "torque_nm": load[1],
            "axial_n": load[2],
            "bolt_circle_mm": load[3],
            "dimensions": revised,
        }
        folder = work / index
        result = flange_job.run(
            folder, spec, edit, policy=vars(clamp.Policy()), replay=replay
        )
        screen = loads(critic._artifact(folder, "summary.json"))
        require(key(screen) == result["screen_id"], "changed rebuilt drive")
        checks = {}
        for label, delta in (("nominal", 0), ("short", -2)):
            case = screen["cases"][label]
            if "drive" in case:
                checks[label] = keeper_margin.challenge(
                    folder / label,
                    {**case["drive"], "product_id": case["product_id"]},
                    revised,
                    load,
                    delta,
                    phase=edit["phase"],
                    extra_loss_mm=loss,
                )
        passed = (
            screen["status"] == "screen_pass"
            and len(checks) == 2
            and all(r["meets_shift_control"] for r in checks.values())
        )
        return {
            "trials": trials,
            "hub": hub,
            "checks": checks,
            "screen_id": key(screen),
            "paired": passed,
        }

    with TemporaryDirectory(dir=output.parent) as tmp:
        work = output if replay else Path(tmp)
        with ThreadPoolExecutor(max_workers=2) as pool:
            rows = dict(zip(indices, pool.map(build, indices), strict=True))
        summary = {
            "schema": "keeper-revision/1",
            "parent": PARENT,
            "stress_id": key(prior),
            "extra_loss_mm": loss,
            "authorship": "deterministic engineering alternatives",
            "designs": rows,
            "paired": [i for i, v in rows.items() if v["paired"]],
            "release": "HOLD",
            "manufacturing_qualified": False,
        }
        raw = attachment.encode(summary)
        if replay:
            require(
                critic._artifact(output, "summary.json") == raw,
                "changed keeper revisions",
            )
        else:
            (work / "summary.json").write_bytes(raw)
            work.rename(output)
    return {
        "revision_id": key(summary),
        "paired": summary["paired"],
        "replayed": replay,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "baseline", "repair", "revision", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
