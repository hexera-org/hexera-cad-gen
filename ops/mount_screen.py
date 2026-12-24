"""Offline stress test for unchanged rotor and cartridge programs, not scale/1 scores."""

import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, critic, flange, journal, product, recipes
from data_gen.cad.benchmark import ERRORS
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import scale_checks, scale_pilot, vehicle_checks
from .vehicle_checks import require

FAMILIES = ("rotor", "housing")
SCHEMA = "mount-screen/1"


def settings(family, i):
    if family not in FAMILIES:
        raise ValueError("unknown mounting family")
    _, _, nominal, edit = scale_pilot.task(family, i)
    # A third size at an endpoint, never a copy of either previous setting.
    if family == "rotor":
        count = next(
            n for n in (36, 24, 35) if n not in (nominal["vanes"], edit["vanes"])
        )
        stress = {"vanes": count}
    else:
        stress = {"journal": 20, "bolts": 7}
    return {"nominal": {}, "edit": edit, "stress": stress}


def rotor(folder, report, vanes):
    require(len(report["members"]) == 1, "rotor count")
    name = next(iter(report["members"]))
    raw = critic._artifact(folder, name + "/model.step")
    require(
        attachment.digest(raw) == report["members"][name]["step_sha256"],
        "changed rotor",
    )
    pattern = flange.Pattern(
        count=5,
        pitch_radius=56,
        hole_radius=8,
        bottom=42,
        top=50,
        register_radius=32.5,
        register_end=42,
        support="zmax",
        stock=4,
    )
    holes = [["z", x, y, 42, 8, 8] for x, y in pattern.centers()]
    # Gauge the complete mounting annulus except the five fastener holes;
    # test the whole cavity rather than just the lower register edge.
    mount = flange.inspect(
        raw,
        pattern,
        extra=[
            {"shape": ["ring_z", 0, 0, 42, 8, 32.5, 68], "except": holes},
            {"shape": ["z", 0, 0, 0, 42, 66], "void_bounds": [-66, -66, 0, 66, 66, 42]},
        ],
    )
    audit = vehicle_checks.rotor(folder, vanes)
    require(
        max(row[0] for row in audit["tracks_mm"]) <= 103.5 + flange.EPS, "pad margin"
    )
    return {"mount": mount, "disc": audit}


def cartridge(folder, report, dims):
    # Keep the original sleeve geometry, annular stock and access gates.
    # Independently classify *every* opening on the mounting face below.
    audit = scale_checks.housing(folder, report, **dims, distinguish_reliefs=True)
    raw = critic._artifact(folder, "housing/model.step")
    sleeve = critic._artifact(folder, "sleeve/model.step")
    pattern = flange.Pattern(
        count=dims["bolts"],
        pitch_radius=38,
        hole_radius=3.5,
        bottom=-16,
        top=-8,
        register_radius=dims["journal"] + 3.2,
        register_end=16,
        support="zmin",
        stock=4,
        relief_range=(5, 8),
    )
    mount = flange.inspect(raw, pattern, tool_end=16)
    contract = {
        "shaft": "sleeve",
        "bearing": "housing",
        "axis": "z",
        "station_mm": [0, 0, 0],
        "datum_tolerance_mm": 0.001,
        "minimum_engagement_mm": 32,
        "axial_float_mm": 0.5,
        "shaft_radius_error_mm": 0.015,
        "bore_radius_error_mm": 0.015,
        "relative_offset_mm": 0.005,
        "radial_gap_mm": [0.16, 0.24],
    }
    journal.contract(report["members"], [contract])
    fit = journal.check(sleeve, raw, ["sleeve", "housing"], contract)
    require(fit["status"] == "pass", "tolerance stack")
    return {"mount": mount, "cartridge": audit, "fit": fit}


def trial(folder, entry, changes, *, replay):
    family, i = entry["case"]
    recipe = entry["answer"]
    if entry["provider_status"] != "completed" or recipe is None:
        return {"status": "response"}
    nominal = scale_pilot.task(family, i)[2]
    dims = {**nominal, **changes}
    result = {"recipe_id": key(recipe), "dimensions": dims}
    stage = "schema"
    try:
        scale_checks.validate(recipe, family, nominal, changes, derived_study=True)
        require("motion" not in recipe, "static product")
        if family == "rotor":
            result["name_conforms"] = [p["name"] for p in recipe["parts"]] == ["rotor"]
        stage = "build"
        built = product.run(folder, recipe, overrides=changes, replay=replay)
        result["product_id"] = built["product_id"]
        stage = "geometry"
        report = loads(critic._artifact(folder, "product.json"))
        require(key(report) == built["product_id"], "changed product")
        audit = (
            rotor(folder, report, dims["vanes"])
            if family == "rotor"
            else cartridge(folder, report, dims)
        )
    except ERRORS as exc:
        if replay and stage == "build":
            raise ValueError("changed mounting product") from exc
        label = str(exc)[:120] if isinstance(exc, ValueError) else type(exc).__name__
        return {**result, "status": stage, "issue": label}
    return {**result, "status": "pass", "audit": audit}


def evaluate(folder, entry, changes, previous):
    if previous is not None and "product_id" not in previous:
        with TemporaryDirectory(dir=folder.parent) as work:
            return trial(Path(work) / "scratch", entry, changes, replay=False)
    return trial(folder, entry, changes, replay=previous is not None)


def summarize(rows):
    return {
        "submissions": len(rows),
        "settings": sum(map(len, rows)),
        "built": sum("product_id" in r for row in rows for r in row.values()),
        "paired": sum(
            all(row[k]["status"] == "pass" for k in ("nominal", "edit")) for row in rows
        ),
        "all_three": sum(
            all(row[k]["status"] == "pass" for k in ("nominal", "edit", "stress"))
            for row in rows
        ),
        "outcomes": dict(Counter(r["status"] for row in rows for r in row.values())),
    }


def run(root, output, *, replay=False):
    if output.resolve().is_relative_to(ROOT) or output.resolve().is_relative_to(
        root.resolve()
    ):
        raise ValueError("use separate external study directory")
    if replay:
        recipes.private(output)
        previous = loads(critic._artifact(output, "screen.json"))["cases"]
    else:
        output.mkdir(mode=0o700)
    seen = set()
    entries = {}
    for i in range(scale_pilot.ROUNDS):
        for entry in scale_pilot.restore(root, i, seen):
            family = entry["case"][0]
            if family in FAMILIES:
                entries[f"{family}-{i}"] = entry
    jobs = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for name, entry in entries.items():
            jobs[name] = {
                label: pool.submit(
                    evaluate,
                    output / (name + "-" + label),
                    entry,
                    changes,
                    previous[name][label] if replay else None,
                )
                for label, changes in settings(*entry["case"]).items()
            }
    cases = {
        name: {k: v.result() for k, v in row.items()} for name, row in jobs.items()
    }
    summary = {
        f: summarize([cases[n] for n, e in entries.items() if e["case"][0] == f])
        for f in FAMILIES
    }
    report = {
        "schema": SCHEMA,
        "plan_id": key(scale_pilot.plan()),
        "inputs_id": key(entries),
        "cases": cases,
        "summary": summary,
        "retrospective": True,
        "manufacturing_qualified": False,
    }
    if replay:
        if attachment.encode(report) != critic._artifact(output, "screen.json"):
            raise ValueError("mounting evidence diverged")
    else:
        (output / "screen.json").write_bytes(attachment.encode(report))
    return {"screen_id": key(report), "replay": replay, "summary": summary}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
