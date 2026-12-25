"""Unranked width sensitivity, not a repair, new submission or manufacturing claim."""

import argparse
import json
import math
from pathlib import Path

from data_gen.cad import attachment, critic, recipes
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import redesign_pilot as pilot
from . import redesign_review as review
from .vehicle_checks import require


def sensitivity(stations):
    def limit(loss):
        return review.peak([[y, w - loss] for y, w in stations])["limit_n"]

    base = limit(0)
    low, high = 0.0, min(w for _, w in stations) - 0.01
    if base >= pilot.TARGET:
        require(limit(high) < pilot.TARGET, "unbracketed width threshold")
        for _ in range(48):
            mid = (low + high) / 2
            if limit(mid) >= pilot.TARGET:
                low = mid
            else:
                high = mid
    return {
        "nominal_n": base,
        "max_uniform_loss_mm": low,
        "reduced_n": {str(loss): limit(loss) for loss in (0.01, 0.05, 0.1)},
    }


def run(campaign, loads_root, output, study, *, expected, replay=False):
    require(
        not any(
            study.resolve().is_relative_to(p.resolve())
            for p in (ROOT, campaign, loads_root, output)
        ),
        "external output required",
    )
    _, jobs, calls = pilot.restore(campaign, loads_root, output)
    root = output / "review"
    recipes.private(root)
    summary = loads(critic._artifact(root, "summary.json"))
    require(
        key(summary) == expected and summary["calls_id"] == key(calls),
        "changed redesign evidence",
    )
    rows = {}
    results = {}
    for (i, style, _), call in zip(jobs, calls, strict=True):
        tag = f"{i}-{style}"
        for label in ("nominal", "edit"):
            name = tag + "-" + label
            row = loads(critic._artifact(root, name + ".json"))
            require(key(row) == summary["cases"][name], "changed setting")
            rows[name] = row
        if not all(
            rows[tag + "-" + k]["status"] == "pass" for k in ("nominal", "edit")
        ):
            continue
        result = sensitivity(call["answer"]["stations"])
        for label in ("nominal", "edit"):
            require(
                math.isclose(
                    result["nominal_n"],
                    rows[tag + "-" + label]["web"]["limit_n"],
                    abs_tol=1e-8,
                ),
                "different stress profile",
            )
        results[tag] = result
    require(review.rank(rows) == summary["ranking"], "changed ranking")
    data = {
        "review_id": expected,
        "unranked": True,
        "manufacturing_qualified": False,
        "cases": results,
    }
    raw = attachment.encode(data)
    if replay:
        recipes.private(study)
        require(
            raw == critic._artifact(study, "reserve.json"), "changed width sensitivity"
        )
    else:
        study.mkdir(mode=0o700)
        (study / "reserve.json").write_bytes(raw)
    return {"reserve_id": key(data), "replayed": replay, "results": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for k in ("campaign", "loads_root", "output", "study"):
        parser.add_argument(k, type=Path)
    parser.add_argument("--expected", required=True)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
