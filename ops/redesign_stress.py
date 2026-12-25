"""Unranked STEP rebuild at a prescribed 0.05 mm loss of full web width."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, critic, edits, parallel_loads, recipes
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import drive_loads, scale_review
from . import redesign_pilot as pilot
from . import redesign_review as review
from .vehicle_checks import require

LOSS = 0.05


def reduced(parent, answer):
    recipe = pilot.apply(parent, answer)
    changed = deepcopy(recipe)
    for part in changed["parts"]:
        if part["name"] not in ("lever", "horn"):
            continue
        shape = part["program"][0]["shape"]
        for j in range(6, len(shape), 2):
            shape[j] -= math.copysign(LOSS / 2, shape[j])
    return recipe, changed


def evaluate(folder, reference, entry, label, stations, previous):
    row = scale_review.evaluate(folder, entry, label == "edit", previous)
    if row["status"] != "pass":
        return row
    # Here material must be removed relative to the *revision*, not added
    # relative to the first draft. The original scope checks remain unchanged.
    before = loads(critic._artifact(reference, "product.json"))
    after = loads(critic._artifact(folder, "product.json"))
    require(
        before["motion"]["contract"] == after["motion"]["contract"]
        and before["members"].keys() == after["members"].keys(),
        "changed stress topology",
    )
    deltas = {}
    for name, member in before["members"].items():
        if name not in ("lever", "horn"):
            require(member == after["members"][name], "unexpected stress edit")
            continue
        blobs = [
            critic._artifact(path, name + "/model.step") for path in (reference, folder)
        ]
        require(
            [attachment.digest(raw) for raw in blobs]
            == [member["step_sha256"], after["members"][name]["step_sha256"]],
            "unbound web",
        )
        delta = edits.compare(*blobs, {"mode": "remove", "minimum_change_mm3": 0.01})
        require(
            delta["status"] == "pass" and delta["added"]["volume_mm3"] == 0,
            "unexpected stock addition",
        )
        deltas[name] = delta
    grids = {}
    for grid, inset in [("refined", 6), ("near", 5.5)]:
        measured = drive_loads.analyze(
            folder, row, entry["answer"], pilot.POLICY, inset=inset
        )
        parallel_loads.verify(measured, pilot.POLICY)
        for branch in ("lever", "horn"):
            for cut in measured["sections"][branch]:
                w = review.width_at(stations, cut["station_mm"]) - LOSS
                require(
                    abs(cut["area_mm2"] - 4 * w) < 1e-5
                    and abs(cut["offset_mm"]) < 1e-5,
                    "incorrect stress width",
                )
        grids[grid] = measured
    sampled = min(r["screen_limit_n"] for r in grids.values())
    limit = review.peak([[y, w - LOSS] for y, w in stations])["limit_n"]
    return {
        **row,
        "status": "pass" if min(sampled, limit) >= pilot.TARGET else "reject",
        "failures": [] if min(sampled, limit) >= pilot.TARGET else ["load"],
        "sampled_limit_n": sampled,
        "web_limit_n": limit,
        "grids": grids,
        "removal": deltas,
    }


def run(campaign, loads_root, output, study, *, expected, replay=False):
    require(
        not any(
            study.resolve().is_relative_to(p.resolve())
            for p in (ROOT, campaign, loads_root, output)
        ),
        "external output required",
    )
    if replay:
        recipes.private(study)
    elif study.exists() or study.is_symlink():
        raise ValueError("new stress directory required")
    parents, jobs, calls = pilot.restore(campaign, loads_root, output)
    root = output / "review"
    recipes.private(root)
    summary = loads(critic._artifact(root, "summary.json"))
    require(
        key(summary) == expected and summary["calls_id"] == key(calls),
        "changed source review",
    )
    pending = {}
    with TemporaryDirectory(dir=study.parent) as tmp:
        dest = study if replay else Path(tmp)
        with ThreadPoolExecutor(max_workers=3) as pool:
            for (i, style, _), call in zip(jobs, calls, strict=True):
                tag = f"{i}-{style}"
                if tag not in {r["attempt"] for r in summary["ranking"][str(i)]}:
                    continue
                original, changed = reduced(parents[i]["recipe"], call["answer"])
                entry = {
                    "case": ["drive", i],
                    "answer": changed,
                    "provider_status": "completed",
                }
                for label in ("nominal", "edit"):
                    name = tag + "-" + label
                    prior = loads(critic._artifact(root, name + ".json"))
                    require(
                        key(prior) == summary["cases"][name]
                        and prior["status"] == "pass",
                        "changed baseline setting",
                    )
                    drive_loads.geometry(root / name, prior, original)
                    previous = (
                        loads(critic._artifact(dest, name + ".json"))
                        if replay
                        else None
                    )
                    pending[name] = pool.submit(
                        evaluate,
                        dest / name,
                        root / name,
                        entry,
                        label,
                        call["answer"]["stations"],
                        previous,
                    )
        rows = {k: v.result() for k, v in pending.items()}
        pairs = sorted({k.rsplit("-", 1)[0] for k in rows})
        passes = [
            tag
            for tag in pairs
            if all(rows[tag + "-" + k]["status"] == "pass" for k in ("nominal", "edit"))
        ]
        result = {
            "review_id": expected,
            "unranked": True,
            "manufacturing_qualified": False,
            "width_loss_mm": LOSS,
            "cases": {k: key(row) for k, row in rows.items()},
            "paired_passes": passes,
        }
        for name, row in {**rows, "summary": result}.items():
            raw = attachment.encode(row)
            if replay:
                require(
                    raw == critic._artifact(dest, name + ".json"),
                    "changed stress evidence",
                )
            else:
                (dest / (name + ".json")).write_bytes(raw)
        if not replay:
            dest.rename(study)
    return {
        "stress_id": key(result),
        "replayed": replay,
        "attempts": len(pairs),
        "settings": len(rows),
        "paired_passes": passes,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for k in ("campaign", "loads_root", "output", "study"):
        parser.add_argument(k, type=Path)
    parser.add_argument("--expected", required=True)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
