"""Engineering alternatives for preload failures. Never edit or rescore Astra evidence."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, clamp, coupling, critic, flange_joint, recipes
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import clamp_study, coupling_pilot, flange_review
from .vehicle_checks import require

BASE = "3bb5d89014dc5ff34492762729e4d50aacaf3a7ee573a4030f9fe8fca77f85dc"


def reference(source, name, case, prior):
    root = source / name
    report = loads(critic._artifact(root, "product.json"))
    recipe = loads(critic._artifact(root, "recipe.json"))
    joint = loads(critic._artifact(source / (name + "-installed"), "joint.json"))
    require(
        key(report) == case["product_id"] == joint["source_id"]
        and key(recipe) == report["recipe_id"]
        and key(joint) == case["joint"]["joint_id"] == prior["source_id"],
        "changed reference geometry",
    )
    dims = {k: recipe["dimensions"][k] for k in coupling.FIELDS}
    edit = {k: dims[k] for k in ("flange", "thick", "holes")}
    edit.update(
        plate=joint["hardware_recipe"]["dimensions"]["plate"],
        phase=recipe["dimensions"]["phase"],
    )
    return report, dims, edit, joint


def run(source, baseline, output, *, replay=False):
    for folder in (source, baseline):
        recipes.private(folder)
    parent = loads(critic._artifact(source, "summary.json"))
    before = loads(critic._artifact(baseline, "summary.json"))
    require(
        key(parent) == clamp_study.PARENT and key(before) == BASE, "unexpected baseline"
    )
    require(
        not any(
            output.resolve().is_relative_to(p.resolve())
            for p in (ROOT, source.parent, baseline)
        ),
        "use separate output",
    )
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("new revision folder required")
    specs = {}
    for name, prior in before["cases"].items():
        if "preload_window" not in prior["failures"]:
            continue
        load = coupling_pilot.LOADS[int(name[:2]) % 4]
        report, dims, edit, _ = reference(source, name, parent["cases"][name], prior)
        proposal = clamp.size_pattern(prior["inputs"], clamp.Policy())
        require(proposal["selected"] is not None, "no feasible pattern")
        revised = {**edit, **proposal["selected"]}
        changes = flange_joint.revise(dims, revised, load[0], load[3])
        hardware = flange_joint.hardware(changes, revised, load[0], load[3])
        specs[name] = (load, changes, revised, hardware, report, proposal)
    require(len(specs) == 8, "incomplete repair set")
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        install = flange_review.library(work, [spec[3][-1] for spec in specs.values()])
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = {
                name: pool.submit(
                    flange_review.trial,
                    work,
                    name,
                    *spec[:4],
                    -2 if name.endswith("short") else 0,
                    install,
                    spec[4],
                )
                for name, spec in specs.items()
            }
        rows = {k: job.result() for k, job in jobs.items()}
        dest = work / "threaded"
        dest.mkdir(mode=0o700)
        result = clamp_study.upgrade(
            work, dest, {k: (r, specs[k][0]) for k, r in rows.items()}, clamp.Policy()
        )
        (dest / "summary.json").write_bytes(attachment.encode(result))
        paired = [
            i
            for i in range(16)
            if f"{i:02}-nominal" in rows
            and all(
                result["cases"][f"{i:02}-{label}"]["status"] == "screen_pass"
                for label in ("nominal", "short")
            )
        ]
        summary = {
            "schema": "clamp-repair/1",
            "parent": BASE,
            "cases": rows,
            "proposals": {n: s[-1] for n, s in specs.items()},
            "threaded_id": key(result),
            "paired": paired,
            "authorship": "deterministic engineering revision",
            "release": "HOLD",
            "manufacturing_qualified": False,
        }
        flange_review.publish(work, output, summary, replay)
    return {
        "revision_id": key(summary),
        "paired": paired,
        "settings": len(rows),
        "replayed": replay,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "baseline", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
