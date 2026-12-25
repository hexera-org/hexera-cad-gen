"""Compare two pinned sampling grids and calculate web-only sizing diagnostics."""

import argparse
import json
import math
from dataclasses import replace
from pathlib import Path

from data_gen.cad import attachment, critic, link_loads, parallel_loads, recipes
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import drive_loads
from .vehicle_checks import require


def read(root, expected, policy):
    recipes.private(root)
    summary = loads(critic._artifact(root, "summary.json"))
    require(
        key(summary) == expected
        and key(summary["plan"]) == key(drive_loads.load_plan(policy)),
        "unexpected load screen",
    )
    rows = {}
    for i in range(drive_loads.scale_pilot.ROUNDS):
        for setting in ("nominal", "edit"):
            name = f"{i}-{setting}"
            row = loads(critic._artifact(root, name + ".json"))
            require(key(row) == summary["cases"][name], "changed load case")
            rows[name] = row
    require(
        summary["submissions"] == drive_loads.summarize(rows, policy),
        "inconsistent paired verdicts",
    )
    return summary["parent_id"], rows


def compare(coarse, fine, policy):
    if "excluded" in coarse:
        require(coarse == fine, "different exclusions")
        return coarse
    require(coarse["product_id"] == fine["product_id"], "different CAD products")
    parallel_loads.verify(coarse, policy)
    parallel_loads.verify(fine, policy)
    require(
        fine["screen_limit_n"] <= coarse["screen_limit_n"] + 1e-6,
        "refinement lost critical sample",
    )
    for branch, points in coarse["sections"].items():
        for a, b in zip(points, fine["sections"][branch][::4], strict=True):
            require(
                all(
                    abs(a[k] - b[k]) < 1e-6
                    for k in ("station_mm", "area_mm2", "iz_mm4", "it_mm4", "offset_mm")
                ),
                "changed shared cut",
            )
    peak = max(v["per_n"] for v in fine["critical"].values())
    modes = sorted(
        k
        for k, v in fine["critical"].items()
        if math.isclose(v["per_n"], peak, rel_tol=1e-7)
    )
    sizing = {}
    for target in (100, 200):
        widths = link_loads.size_webs(fine, policy, target)
        (verdict,) = [c for c in fine["cases"] if c["force_n"] == target]
        for branch, points in widths.items():
            require(
                (max(v["deficit_mm"] for v in points) > 1e-7)
                == (branch + "_normal" in verdict["failures"]),
                "width and stress disagree",
            )
        sizing[str(target)] = widths
    return {
        "coarse_limit_n": coarse["screen_limit_n"],
        "refined_limit_n": fine["screen_limit_n"],
        "change_pct": 100 * (fine["screen_limit_n"] / coarse["screen_limit_n"] - 1),
        "limiting_modes": modes,
        "sizing": sizing,
        "verdict_changed": any(
            a["status"] != b["status"]
            for a, b in zip(coarse["cases"], fine["cases"], strict=True)
        ),
    }


def run(base, refined, output, *, base_id, refined_id, replay=False):
    require(
        not output.resolve().is_relative_to(ROOT)
        and not any(
            output.resolve().is_relative_to(p.resolve()) for p in (base, refined)
        ),
        "use separate external output",
    )
    parent, rows = read(base, base_id, drive_loads.POLICY)
    policy = replace(drive_loads.POLICY, stations=65, intervals=400)
    source, dense = read(refined, refined_id, policy)
    require(parent == source, "different source studies")
    cases = {k: compare(row, dense[k], policy) for k, row in rows.items()}
    result = {
        "schema": "drive-load-diagnostic/1",
        "base_id": base_id,
        "refined_id": refined_id,
        "cases": cases,
        "manufacturing_qualified": False,
    }
    raw = attachment.encode(result)
    if replay:
        recipes.private(output)
        require(
            critic._artifact(output, "diagnostics.json", 16 * 1024**2) == raw,
            "changed sizing diagnostics",
        )
    else:
        output.mkdir(mode=0o700)
        (output / "diagnostics.json").write_bytes(raw)
    measured = [r for r in cases.values() if "excluded" not in r]
    return {
        "diagnostic_id": key(result),
        "settings": len(measured),
        "verdict_changes": sum(r["verdict_changed"] for r in measured),
        "max_change_pct": max((abs(r["change_pct"]) for r in measured), default=None),
        "replayed": replay,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for k in ("base", "refined", "output"):
        parser.add_argument(k, type=Path)
    parser.add_argument("--base-id", required=True)
    parser.add_argument("--refined-id", required=True)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
