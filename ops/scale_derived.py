"""Offline counterfactual: unmodified submissions and a derived-dimension compiler."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from data_gen import ledger
from data_gen.cad import critic, product, recipes
from data_gen.cad.benchmark import ERRORS
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import scale_checks, scale_pilot


def study(folder, entry, edit):
    family, i = entry["case"]
    _, _, nominal, changes = scale_pilot.task(family, i)
    if not edit:
        changes = {}
    recipe = entry["answer"]
    stage = "schema"
    try:
        scale_checks.validate(recipe, family, nominal, changes, derived_study=True)
        stage = "build"
        built = product.run(folder, recipe, overrides=changes)
    except ERRORS as exc:
        return {
            "status": stage,
            "error": str(exc)[:128]
            if isinstance(exc, ValueError)
            else type(exc).__name__,
        }
    rebuilt = product.run(folder, recipe, overrides=changes, replay=True)
    if rebuilt != {**built, "replayed": True}:
        raise ValueError("changed derived product")
    try:
        audit = scale_checks.measure(
            folder, family, {**nominal, **changes}, built["product_id"]
        )
    except ERRORS as exc:
        return {
            **rebuilt,
            "status": "checks",
            "error": str(exc)[:128]
            if isinstance(exc, ValueError)
            else type(exc).__name__,
        }
    return {
        "status": "checks" if audit.get("failures") else "geometry_only",
        "audit": audit,
        **rebuilt,
    }


def run(root, output, rounds):
    if (
        not 1 <= rounds <= scale_pilot.ROUNDS
        or output.resolve().is_relative_to(ROOT)
        or output.resolve().is_relative_to(root.resolve())
    ):
        raise ValueError("use a new independent external study directory")
    output.mkdir(mode=0o700)
    seen = set()
    jobs = {}
    ids = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        for i in range(rounds):
            calls = scale_pilot.restore(root, i, seen)
            folder = root / str(i) / "cad"
            recipes.private(folder)
            review = loads(critic._artifact(folder, "review.json"))
            if review["calls_id"] != key(calls) or review["plan_id"] != key(
                scale_pilot.plan()
            ):
                raise ValueError("unbound round")
            for entry in calls:
                f = entry["case"][0]
                if review["cases"][f + "-nominal"]["status"] != "schema":
                    continue
                recipe = entry["answer"]
                if (
                    not isinstance(recipe, dict)
                    or not isinstance(recipe.get("dimensions"), dict)
                    or not any(
                        isinstance(v, str) for v in recipe["dimensions"].values()
                    )
                ):
                    continue
                name = f"{i}-{f}"
                ids[name] = key(recipe)
                for label in ("nominal", "edit"):
                    tag = name + "-" + label
                    jobs[tag] = pool.submit(study, output / tag, entry, label == "edit")
    cases = {k: v.result() for k, v in jobs.items()}
    ledger.durable(
        output / "study.json",
        {
            "unranked": True,
            "manufacturing_qualified": False,
            "recipe_ids": ids,
            "cases": cases,
        },
    )
    return {k: v["status"] for k, v in cases.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--rounds", type=int, default=scale_pilot.ROUNDS)
    print(json.dumps(run(**vars(parser.parse_args()))))
