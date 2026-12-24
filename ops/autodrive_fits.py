"""Offline radius recentering study; never include these edits in the competition."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from itertools import product as combinations
from pathlib import Path

from data_gen.cad import attachment, critic, product, recipes
from data_gen.strict import key, loads

from . import autodrive_checks as checks
from . import autodrive_repair as repair

WINNER = "08feb125e528f56a8cb9e22e4b174aed8ab018148309e1f6456d42e7fddf322e"
ERROR = 0.015


def settings():
    # Leave a positive allowance on both sides even at independent extremes.
    pin = 2.5 + 0.02
    bore = pin + (0.16 + 0.24) / 2
    boss = bore + 2 + 0.08
    for pitch in (120, 132):
        for i, (a, b) in enumerate([(0, 0), *combinations((-1, 1), repeat=2)]):
            yield (
                f"p{pitch}-{i}",
                {
                    "pitch": pitch,
                    "pin_radius": round(pin + a * ERROR, 3),
                    "bore_radius": round(bore + b * ERROR, 3),
                    "boss_radius": round(boss, 3),
                },
            )


def trial(folder, answer, changes, replay):
    result = product.run(folder, answer, overrides=changes, replay=replay)
    row = checks.check(folder, changes["pitch"])
    if row["status"] != "pass":
        raise ValueError("failed fit study")
    expected = changes["bore_radius"] - changes["pin_radius"]
    report = loads(critic._artifact(folder, "product.json"))
    for land in report["motion"]["journals"]:
        if abs(land["nominal_gap_mm"] - expected) > 1e-6:
            raise ValueError("ineffective radius edit")
    return {
        "product_id": result["product_id"],
        "gap_mm": expected,
        "changes": changes,
        "motion": row["motion"],
        "moving_mm3": row["moving_mm3"],
        "box_margin_mm": min(row["margins_mm"].values()),
        "interfaces_id": key(row["interfaces"]),
    }


def run(root, *, replay=False):
    answer = repair.revised(root)[1]
    if key(answer) != WINNER:
        raise ValueError("unreviewed dimensional model")
    folder = root / "fit-study"
    if replay:
        recipes.private(folder)
    else:
        folder.mkdir(mode=0o700)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {
            name: pool.submit(trial, folder / name, answer, changes, replay)
            for name, changes in settings()
        }
    rows = {k: v.result() for k, v in jobs.items()}
    raw = attachment.encode(rows)
    if replay:
        if critic._artifact(folder, "review.json") != raw:
            raise ValueError("changed fit evidence")
    else:
        (folder / "review.json").write_bytes(raw)
    return {
        "study_id": key(rows),
        "settings": len(rows),
        "minimum_mm": min(v["motion"]["lower_bound_mm"] for v in rows.values()),
        "replayed": replay,
        "manufacturing_qualified": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
