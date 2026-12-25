"""Unranked axial lost-motion challenge using the original exported couplings."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, coupling_check, critic, recipes
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import coupling_pilot as pilot
from .vehicle_checks import require


def onset(outside, hole, *, keeper_gap=0.5):
    """Centered wire, pin axis on X. First contact at the hub cross-hole lip."""
    if not 0 < hole < outside or keeper_gap not in (0.3, 0.5):
        raise ValueError("invalid cross section")
    return keeper_gap + (outside - math.sqrt(outside**2 - hole**2)) / 2


def challenge(
    folder,
    prior,
    answer,
    load,
    change,
    *,
    phase=None,
    extra_loss_mm=0,
    lugs=False,
    relieved=False,
    profile=None,
    keeper_gap=0.5,
):
    controls = pilot.plan()["controls"]
    nominal = controls["pin_walk_mm"]
    allowance = prior["interfaces"]["wire_radial_mm"]
    if (
        type(extra_loss_mm) not in (int, float)
        or not 0 <= extra_loss_mm < nominal - allowance
    ):
        raise ValueError("invalid extra lost motion")
    allowance += extra_loss_mm
    controls["pin_walk_mm"] = round(nominal - allowance, 8)
    measured = coupling_check.audit(
        folder,
        prior["product_id"],
        answer,
        load,
        change,
        controls,
        phase=phase,
        lugs=lugs,
        relieved=relieved,
        profile=profile,
        keeper_gap=keeper_gap,
    )
    require(measured["interfaces"] == prior["interfaces"], "different cross drive")
    limit = onset(
        answer["hub"], answer["pin"] + 2 * answer["drill"], keeper_gap=keeper_gap
    )
    results = []
    for travel, row in [(nominal, prior), (controls["pin_walk_mm"], measured)]:
        volume = row["audit"]["controls_mm3"]["-1"]["keeper"]
        results.append(
            {
                "wire_shift_mm": travel,
                "overlap_mm3": volume,
                "blocked": volume >= controls["minimum_intersection_mm3"],
            }
        )
    return {
        "product_id": prior["product_id"],
        "centered_onset_mm": limit,
        "pin_travel_with_wire_play_mm": limit + allowance,
        "results": results,
        "meets_shift_control": results[-1]["blocked"],
    }


def run(campaign, output, *, expected, replay=False):
    require(
        not any(output.resolve().is_relative_to(p.resolve()) for p in (ROOT, campaign)),
        "separate external output required",
    )
    calls = pilot.restore(campaign)
    root = campaign / "review"
    recipes.private(root)
    summary = loads(critic._artifact(root, "summary.json"))
    require(
        key(summary) == expected and summary["calls_id"] == key(calls), "changed review"
    )
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("new study required")
    jobs = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for i, entry in enumerate(calls):
            for label, change in [("nominal", 0), ("short", -2)]:
                name = f"{i:02}-{label}"
                prior = loads(critic._artifact(root, name + ".json"))
                require(
                    summary["cases"][name] == key(prior) and "audit" in prior,
                    "missing original audit",
                )
                jobs[name] = pool.submit(
                    challenge,
                    root / name,
                    prior,
                    entry["answer"],
                    pilot.LOADS[i % 4],
                    change,
                )
    rows = {name: job.result() for name, job in jobs.items()}
    passed = [
        i
        for i in summary["paired"]
        if all(
            rows[f"{i:02}-{label}"]["meets_shift_control"]
            for label in ("nominal", "short")
        )
    ]
    result = {
        "review_id": expected,
        "cases": rows,
        "unranked": True,
        "paired": passed,
        "manufacturing_qualified": False,
    }
    raw = attachment.encode(result)
    if replay:
        require(critic._artifact(output, "margin.json") == raw, "changed sensitivity")
    else:
        with TemporaryDirectory(dir=output.parent) as tmp:
            (Path(tmp) / "margin.json").write_bytes(raw)
            Path(tmp).rename(output)
    return {"margin_id": key(result), "paired": passed, "replayed": replay}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--expected", required=True)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
