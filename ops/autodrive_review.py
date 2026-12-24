"""Offline evaluation of complete cassette submissions. No inference here."""

import argparse
import json
import math
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from data_gen.cad import attachment, critic, product, recipes
from data_gen.strict import key, loads

from . import autodrive_checks as checks
from . import autodrive_pilot as pilot


def evaluate(folder, recipe, pitch, *, replay):
    changes = {} if pitch == 120 else {"pitch": pitch}
    stage = "schema"
    try:
        if (
            not isinstance(recipe, dict)
            or recipe["dimensions"]["pitch"] != 120
            or recipe["motion"]["kind"] != "fourbar"
            or len(recipe["parts"]) != 8
        ):
            raise ValueError("missing cassette")
        product.expand(recipe, changes)
        stage = "build"
        result = product.run(folder, recipe, overrides=changes, replay=replay)
        stage = "interfaces"
        audit = checks.check(folder, pitch)
        return {"product_id": result["product_id"], **audit}
    except (
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        ArithmeticError,
        subprocess.SubprocessError,
    ) as exc:
        if replay and stage != "schema":
            raise ValueError("cannot replay cassette") from exc
        return {"status": "unverified", "stage": stage, "error": type(exc).__name__}


def rank(rows):
    scores = []
    for i in range(2):
        pair = [rows[f"{i}-{pitch}"] for pitch in pilot.RULES["pitch"]]
        if all(row["status"] == "pass" for row in pair):
            if not all(
                type(row["score"]) in (int, float)
                and math.isfinite(row["score"])
                and row["score"] > 0
                for row in pair
            ):
                raise ValueError("invalid ranking evidence")
            scores.append((max(row["score"] for row in pair), i))
    return [{"case": i, "worst_score": s} for s, i in sorted(scores)]


def run(root, *, replay=False, corrected=False):
    answers = pilot.initial(root)
    stage = "initial"
    if corrected:
        from . import autodrive_repair

        answers = autodrive_repair.revised(root)
        stage = "revised"
    folder = root / stage
    if replay:
        recipes.private(folder)
    else:
        folder.mkdir(mode=0o700)
    jobs = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        for i, answer in enumerate(answers):
            for pitch in pilot.RULES["pitch"]:
                name = f"{i}-{pitch}"
                jobs[name] = pool.submit(
                    evaluate, folder / name, answer, pitch, replay=replay
                )
    cases = {k: v.result() for k, v in jobs.items()}
    report = {
        "plan_id": key(pilot.plan()),
        "answers_id": key(answers),
        "cases": cases,
        "ranking": rank(cases),
        "manufacturing_qualified": False,
    }
    raw = attachment.encode(report)
    if replay:
        if raw != critic._artifact(folder, "review.json"):
            raise ValueError("changed campaign measurements")
    else:
        (folder / "review.json").write_bytes(raw)
    return {
        "review_id": key(report),
        "ranking": report["ranking"],
        "statuses": {k: r["status"] for k, r in cases.items()},
        "replayed": replay,
    }


def restore(root):
    answers = pilot.initial(root)
    report = loads(critic._artifact(root, "initial/review.json"))
    if (
        report["plan_id"] != key(pilot.plan())
        or report["answers_id"] != key(answers)
        or report["ranking"] != rank(report["cases"])
    ):
        raise ValueError("changed initial evidence")
    return answers, report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--corrected", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
