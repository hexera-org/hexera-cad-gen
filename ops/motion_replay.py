"""Build and replay the two motion submissions without network access."""

import argparse
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from data_gen.cad import attachment, critic, product, recipes
from data_gen.strict import key

from . import motion_checks, motion_pilot


def evaluate(folder, name, recipe, alternate, *, replay):
    dimension, nominal, edited = motion_pilot.SETTINGS[name]
    value = edited if alternate else nominal
    changes = {dimension: value} if alternate else {}
    stage = "drawing"
    try:
        if not isinstance(recipe, dict) or recipe["dimensions"][dimension] != nominal:
            raise ValueError("missing nominal assignment")
        product.expand(recipe, changes)
        stage = "construction"
        result = product.run(folder, recipe, overrides=changes, replay=replay)
        stage = "inspection"
        gauges = motion_checks.check(folder, name, value)
        return {"product_id": result["product_id"], **gauges}
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        ArithmeticError,
        subprocess.SubprocessError,
    ) as exc:
        if replay and (folder.exists() or folder.is_symlink()):
            raise ValueError("product replay failed") from exc
        return {"status": "unverified", "stage": stage, "error": type(exc).__name__}


def run(root, folder, *, replay=False):
    answers = motion_pilot.answers(root)
    if replay:
        recipes.private(folder)
    else:
        folder.mkdir(mode=0o700)
    jobs = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        for name, answer in answers.items():
            for alt in (False, True):
                tag = name + ("-alt" if alt else "")
                jobs[tag] = pool.submit(
                    evaluate, folder / tag, name, answer, alt, replay=replay
                )
    cases = {k: v.result() for k, v in jobs.items()}
    report = {
        "plan_id": key(motion_pilot.plan()),
        "drawings_id": key(answers),
        "cases": cases,
        "manufacturing_qualified": False,
    }
    raw = attachment.encode(report)
    if replay:
        if critic._artifact(folder, "review.json") != raw:
            raise ValueError("changed motion review")
    else:
        (folder / "review.json").write_bytes(raw)
    return {
        "review_id": key(report),
        "replayed": replay,
        "cases": {k: r["status"] for k, r in cases.items()},
        "manufacturing_qualified": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    result = run(args.root, args.folder, replay=args.replay)
    print(json.dumps(result))
    raise SystemExit(int(set(result["cases"].values()) != {"pass"}))
