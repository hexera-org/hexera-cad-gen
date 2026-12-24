"""Offline service paths for every accepted cartridge setting of a pinned mount screen."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from data_gen.cad import attachment, critic, recipes, service
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import mount_screen, scale_pilot
from .vehicle_checks import require

POLICY = {"axis": "z", "minimum": 0.1, "separation": 2, "allowance": 0.035}


def evaluate(root, output, name, row, replay):
    folder = root / name
    recipes.private(folder)
    report = loads(critic._artifact(folder, "product.json"))
    require(
        key(report) == row["product_id"] and report["recipe_id"] == row["recipe_id"],
        "changed cartridge source",
    )
    inputs = []
    for tag in ("sleeve", "housing"):
        raw = critic._artifact(folder, tag + "/model.step")
        require(
            attachment.digest(raw) == report["members"][tag]["step_sha256"],
            "changed service member",
        )
        inputs.append(raw)
    filename = name + ".json"
    if replay:
        evidence = loads(critic._artifact(output, filename))
        service.verify(evidence, *inputs, **POLICY)
    else:
        evidence = service.check(*inputs, **POLICY)
        (output / filename).write_bytes(attachment.encode(evidence))
    paths = evidence["paths"]
    return {
        "evidence_id": key(evidence),
        "status": evidence["status"],
        "poses": sum(p["result"]["poses"] for p in paths.values()),
        "adjusted_bound_mm": min(
            p["result"]["adjusted_bound_mm"] for p in paths.values()
        )
        if evidence["status"] == "clear"
        else None,
    }


def run(root, output, *, expected, replay=False):
    recipes.private(root)
    screen = loads(critic._artifact(root, "screen.json"))
    require(
        screen["schema"] == mount_screen.SCHEMA and key(screen) == expected,
        "unexpected mounting study",
    )
    require(
        not output.resolve().is_relative_to(ROOT)
        and not output.resolve().is_relative_to(root.resolve()),
        "use separate external output",
    )
    if replay:
        recipes.private(output)
    else:
        output.mkdir(mode=0o700)
    jobs = {}
    skipped = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i in range(scale_pilot.ROUNDS):
            family = f"housing-{i}"
            for label in mount_screen.settings("housing", i):
                name = family + "-" + label
                row = screen["cases"][family][label]
                if row["status"] != "pass":
                    skipped.append(name)
                    continue
                jobs[name] = pool.submit(evaluate, root, output, name, row, replay)
    cases = {k: v.result() for k, v in jobs.items()}
    clear = [r for r in cases.values() if r["status"] == "clear"]
    summary = {
        "screen_id": expected,
        "policy": POLICY,
        "cases": cases,
        "skipped": skipped,
        "manufacturing_qualified": False,
    }
    if replay:
        require(
            attachment.encode(summary) == critic._artifact(output, "summary.json"),
            "changed service evidence",
        )
    else:
        (output / "summary.json").write_bytes(attachment.encode(summary))
    return {
        "study_id": key(summary),
        "replayed": replay,
        "checked": len(cases),
        "skipped": len(skipped),
        "both_clear": len(clear),
        "poses": sum(row["poses"] for row in cases.values()),
        "minimum_adjusted_mm": min(
            (row["adjusted_bound_mm"] for row in clear), default=None
        ),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--expected", required=True)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
