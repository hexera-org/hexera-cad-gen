"""Compare unchanged Astra plates with separately engineered, formed-end pivots."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, critic, pin_escape, product, recipes, rivet
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from .vehicle_checks import require

REVIEW = "0925df9167589cc5e5bff4b4831e19fbeb116ed498ea508989a5bf77c4306165"


def stops(report):
    checks = []
    for pose in [report["assembly"], *report["motion"]["limits"]]:
        for pivot in report["motion"]["contract"]["pivots"]:
            name = pivot["shaft"]
            xy = pose.get("axes_mm", report["motion"]["metrics"]["axes_mm"])[
                len(checks) % 4
            ]
            walls = pose["walls"][name]
            require(
                len(walls) == 3
                and all(
                    w["axis"] == "z"
                    and not w["inward"]
                    and all(math.dist(p[:2], xy) < 1e-5 for p in w["rims_mm"])
                    for w in walls
                ),
                "missing coaxial heads",
            )
            lower, shaft, upper = sorted(walls, key=lambda w: w["rims_mm"][0][2])
            require(
                abs(shaft["radius_mm"] - 2.5) < 1e-5
                and all(abs(head["radius_mm"] - 3.6) < 1e-5 for head in (lower, upper)),
                "unexpected pin radii",
            )
            bores = []
            for member, z, _ in pivot["bearings"]:
                (bore,) = [
                    w
                    for w in pose["walls"][member]
                    if w["inward"]
                    and w["axis"] == "z"
                    and math.dist(w["rims_mm"][0][:2], xy) < 1e-5
                    and w["rims_mm"][0][2] < z < w["rims_mm"][1][2]
                ]
                bores.append(bore)
            first, last = sorted(bores, key=lambda w: w["rims_mm"][0][2])
            gaps = [
                first["rims_mm"][0][2] - lower["rims_mm"][1][2],
                upper["rims_mm"][0][2] - last["rims_mm"][1][2],
            ]
            overhang = min(
                h["radius_mm"] - b["radius_mm"]
                for h, b in ((lower, first), (upper, last))
            )
            require(
                all(abs(g - 0.25) < 1e-5 for g in gaps) and overhang > 0.89,
                "invalid end capture",
            )
            checks.append(
                {"pin": name, "axial_gaps_mm": gaps, "radial_overhang_mm": overhang}
            )
    require(len(checks) == 12, "missing stop checks")
    return checks


def evaluate(source, dest, name, digest, replay):
    prior = loads(critic._artifact(source, name + ".json"))
    folder = source / name
    old = loads(critic._artifact(folder, "product.json"))
    recipe = loads(critic._artifact(folder, "recipe.json"))
    require(
        key(prior) == digest
        and prior["status"] == "pass"
        and key(old) == prior["product_id"]
        and key(recipe) == old["recipe_id"],
        "changed parent",
    )
    escape = pin_escape.inspect(folder / "assembly.step")
    require(
        escape["assembly_sha256"] == old["assembly"]["assembly_sha256"]
        and len(escape["free_both_ways"]) == 4,
        "unexpected original retention",
    )
    result = product.run(
        dest / name, rivet.headed(recipe), overrides=old["overrides"], replay=replay
    )
    report = loads(critic._artifact(dest / name, "product.json"))
    require(
        key(report) == result["product_id"]
        and all(
            report["members"][k] == old["members"][k]
            for k in ("base", "lever", "rod", "horn")
        ),
        "changed plate",
    )
    checks = stops(report)
    delta = math.fsum(
        (v["volume_mm3"] - old["members"][k]["volume_mm3"]) * 0.0078
        for k, v in report["members"].items()
        if k.startswith("pin_")
    )
    del result["replayed"]
    return {
        **result,
        "original_escape": escape,
        "checks": checks,
        "added_total_g": delta,
        "release": "HOLD",
    }


def run(source, output, *, replay=False):
    recipes.private(source)
    summary = loads(critic._artifact(source, "summary.json"))
    require(
        key(summary) == REVIEW
        and not output.resolve().is_relative_to(source.parent.resolve())
        and not output.resolve().is_relative_to(ROOT),
        "unexpected source or output",
    )
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("new external folder required")
    with TemporaryDirectory(dir=output.parent) as tmp:
        dest = output if replay else Path(tmp)
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = {
                name: pool.submit(evaluate, source, dest, name, digest, replay)
                for name, digest in summary["cases"].items()
                if "-2-" in name
            }
        rows = {n: j.result() for n, j in jobs.items()}
        require(len(rows) == 4, "missing simple-margin case")
        result = {
            "parent": REVIEW,
            "cases": rows,
            "manufacturing_qualified": False,
            "hardware": "engineering addition, formed state only",
        }
        raw = attachment.encode(result)
        if replay:
            require(
                critic._artifact(output, "summary.json") == raw,
                "changed retained drive",
            )
        else:
            (dest / "summary.json").write_bytes(raw)
            dest.rename(output)
    return {
        "retained_id": key(result),
        "settings": len(rows),
        "poses": sum(v["motion"]["poses"] for v in rows.values()),
        "replayed": replay,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
