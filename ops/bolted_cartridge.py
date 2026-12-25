"""Integrate synthetic hardware with previously measured, unchanged Astra cartridges."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import (
    attachment,
    critic,
    fastener,
    flange,
    journal,
    placement,
    product,
    recipes,
)
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import mount_screen, scale_pilot
from .vehicle_checks import require

SCHEMA = "bolted-cartridge/1"


def pattern(dims):
    return flange.Pattern(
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


def source(folder, case):
    recipes.private(folder)
    report = loads(critic._artifact(folder, "product.json"))
    require(
        key(report) == case["product_id"]
        and report["recipe_id"] == case["recipe_id"]
        and set(report["members"]) == {"housing", "sleeve"},
        "unexpected source product",
    )
    raw = {}
    for name in ("housing", "sleeve"):
        blob = critic._artifact(folder, name + "/model.step")
        require(
            attachment.digest(blob) == report["members"][name]["step_sha256"],
            "changed cartridge member",
        )
        raw[name] = blob
    return report, raw


def library(root, patterns, stack):
    """Store a single editable master per distinct expanded hardware part."""
    catalog = {}
    for p in patterns:
        recipe = fastener.hardware(p, stack)
        for item in product.expand(recipe).values():
            digest = key(item)
            if digest not in catalog:
                folder = root / digest
                row = product.build(folder, *item)
                catalog[digest] = (row, critic._artifact(folder, "model.step"))
    return catalog


def check_stack(report, rows, p, s):
    """Recover projection and running clearances from the installed members."""
    pairs = {frozenset(r["parts"]): r for r in report["pairs"]}
    result = []
    for i, (x, y) in enumerate(p.centers()):
        bolt, nut, upper, lower = (
            f"{name}_{i}" for name in ("bolt", "nut", "upper", "lower")
        )
        tip = rows[bolt]["bounds"][2]
        projection = rows[nut]["bounds"][2] - tip
        length = rows[upper]["bounds"][5] - tip
        gap = {}
        # The upper washer touches the head. A global minimum distance is
        # therefore zero even though the shank must clear its bore.
        for name in ("housing", "plate", upper, lower, nut):
            a, b = (
                rows[name]["bounds"][2::3] if name != "housing" else (p.bottom, p.top)
            )
            spec = {
                "axis": "z",
                "station_mm": [x, y, (a + b) / 2],
                "datum_tolerance_mm": 1e-5,
                "radial_gap_mm": [0.1, 1],
                "axial_float_mm": 0,
                "relative_offset_mm": 0,
                "shaft_radius_error_mm": 0,
                "bore_radius_error_mm": 0,
                "minimum_engagement_mm": b - a,
            }
            match = journal.assess(spec, report["walls"][bolt], report["walls"][name])
            require(match["status"] == "pass", "unverified installed bore: " + name)
            gap[name] = match["nominal_gap_mm"]
            if name != upper:
                require(
                    abs(pairs[frozenset((name, bolt))]["distance_mm"] - gap[name])
                    < 1e-5,
                    "unexpected nearby material",
                )
        require(
            all(
                abs(gap[name] - (p.hole_radius - s.shank)) < 1e-5
                for name in ("housing", "plate")
            ),
            "shank registration",
        )
        require(
            all(
                abs(gap[name] - (s.washer_id_radius - s.shank)) < 1e-5
                for name in (upper, lower)
            )
            and abs(gap[nut] - s.thread_envelope_gap) < 1e-5,
            "hardware registration",
        )
        require(
            abs(length - fastener.plan(p, s)["selected"]["length_mm"]) < 1e-5
            and abs(
                projection
                - (length - (p.top - p.bottom + s.plate + 2 * s.washer + s.nut))
            )
            < 1e-5,
            "bolt projection",
        )
        result.append(
            {
                "xy_mm": [x, y],
                "projection_mm": projection,
                "length_mm": length,
                "clearances_mm": gap,
            }
        )
    return result


def integrate(folder, case, install, stack, work):
    report, solids = source(folder, case)
    p = pattern(case["dimensions"])
    choice = fastener.plan(p, stack)
    recipe = fastener.hardware(p, stack)
    kinds = {k: key(v) for k, v in product.expand(recipe).items()}
    layout, seats = fastener.layout(p, stack)
    rows = {name: report["members"][name] for name in solids}
    for name, (kind, offset) in layout.items():
        blob, placed = install(kinds[kind], tuple(offset))
        rows[name] = {**placed["facts"], "step_sha256": placed["step_sha256"]}
        solids[name] = blob
    # Both tools approach from outside the stack. Check the full axial
    # corridors and all bearing annuli on the actual installed STEP members.
    housing = flange.inspect(solids["housing"], p, tool_end=16)
    plate_pattern = flange.Pattern(
        count=p.count,
        pitch_radius=p.pitch_radius,
        hole_radius=p.hole_radius,
        bottom=p.bottom - stack.plate,
        top=p.bottom,
        register_radius=p.register_radius + 2,
        register_end=p.bottom - stack.plate,
        support="zmax",
        stock=p.stock,
    )
    backing = flange.inspect(
        solids["plate"],
        plate_pattern,
        tool_end=p.bottom - stack.plate - stack.washer - stack.nut - 10,
    )
    sleeve = rows["sleeve"]["bounds"]
    sleeve_radius = max(abs(sleeve[j]) for j in (0, 1, 3, 4))
    require(
        sleeve_radius + stack.socket_radius < p.pitch_radius
        and sleeve_radius < plate_pattern.register_radius,
        "sleeve access",
    )
    assembly = product.assemble(work, rows, solids=solids, bearing_seats=seats)
    stations = check_stack(assembly, rows, p, stack)
    return {
        "source_id": case["product_id"],
        "hardware_recipe": recipe,
        "master_ids": kinds,
        "placements": layout,
        "stack": choice,
        "stations": stations,
        "housing": housing,
        "backing": backing,
        "members": rows,
        "assembly": assembly,
        "assembly_sha256": assembly["assembly_sha256"],
        "manufacturing_qualified": False,
    }


def run(root, output, *, expected, replay=False):
    recipes.private(root)
    screen = loads(critic._artifact(root, "screen.json"))
    require(
        key(screen) == expected and screen["schema"] == mount_screen.SCHEMA,
        "unexpected mounting study",
    )
    require(
        not output.resolve().is_relative_to(ROOT)
        and not output.resolve().is_relative_to(root.resolve()),
        "use external output",
    )
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("use a new hardware study directory")
    cases = {}
    skipped = []
    for i in range(scale_pilot.ROUNDS):
        group = f"housing-{i}"
        for label in mount_screen.settings("housing", i):
            case = screen["cases"][group][label]
            name = group + "-" + label
            if case["status"] == "pass":
                cases[name] = case
            else:
                skipped.append(name)
    require(bool(cases), "no verified cartridges")
    stack = fastener.Stack()
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        masters = library(
            work, [pattern(c["dimensions"]) for c in cases.values()], stack
        )

        @lru_cache(maxsize=256)
        def install(digest, offset):
            frame = placement.frame(
                {"offset_mm": list(offset), "axis": [0, 0, 1], "angle_deg": 0}, {}
            )
            return placement.install(masters[digest][1], [frame])

        def build(name, case):
            dest = work / name
            dest.mkdir(mode=0o700)
            result = integrate(root / name, case, install, stack, dest)
            (dest / "joint.json").write_bytes(attachment.encode(result))
            return {
                "joint_id": key(result),
                "assembly_sha256": result["assembly_sha256"],
                "members": len(result["members"]),
                "pairs": len(result["assembly"]["pairs"]),
                "stations": len(result["stations"]),
                "seats": sum("seat" in r for r in result["assembly"]["pairs"]),
            }

        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = {
                name: pool.submit(build, name, case) for name, case in cases.items()
            }
        rows = {k: v.result() for k, v in jobs.items()}
        summary = {
            "schema": SCHEMA,
            "screen_id": expected,
            "stack": asdict(stack),
            "cases": rows,
            "skipped": skipped,
            "masters": {k: v[0] for k, v in masters.items()},
            "manufacturing_qualified": False,
        }
        (work / "summary.json").write_bytes(attachment.encode(summary))
        if replay:
            for path in work.rglob("*"):
                if path.is_file() and path.name in (
                    "joint.json",
                    "summary.json",
                    "assembly.step",
                    "model.step",
                    "model.step.json",
                ):
                    require(
                        critic._artifact(
                            output, str(path.relative_to(work)), 32 * 1024**2
                        )
                        == path.read_bytes(),
                        "changed bolted evidence",
                    )
        else:
            work.rename(output)
    return {
        "study_id": key(summary),
        "replayed": replay,
        "settings": len(rows),
        "skipped": len(skipped),
        **{
            k: sum(row[k] for row in rows.values())
            for k in ("stations", "seats", "members", "pairs")
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--expected", required=True)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
