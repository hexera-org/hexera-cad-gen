"""Bind final STEP exports to installed geometry, recipes and reviewer evidence."""

import csv
import json
import math
import re
from dataclasses import asdict

from data_gen.cad import attachment, clamp, critic, lug_finish
from data_gen.strict import key, loads

from .assembly_vision import FAMILIES
from .strength_study import read
from .vehicle_checks import require

UNITS = {
    "length": "mm",
    "volume": "mm3",
    "torque": "N m",
    "force": "N",
    "stress": "MPa",
    "angle": "deg",
}
HOLD = {"release": "HOLD", "manufacturing_qualified": False}


def write(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n")


def placements(signatures):
    """Exported exemplars retain their station-zero coordinates."""
    result = {}
    for name, sig in signatures.items():
        kind = name.split("_")[0]
        part = (
            "upper_0"
            if kind in ("lower", "upper")
            else kind + "_0"
            if kind in ("bolt", "nut")
            else name
        )
        ref = signatures[part]
        require(
            math.isclose(ref[0], sig[0], rel_tol=1e-7)
            and math.dist(ref[4:], sig[4:]) < 1e-4,
            "non-translational instance",
        )
        result[name] = {
            "file": part + ".step",
            "translation_mm": [
                round(a - b, 12) for a, b in zip(sig[1:4], ref[1:4], strict=True)
            ],
        }
    return result


def stock_history(folder):
    raw = critic._artifact(folder, "model.step")
    sidecar = read(folder, "model.step.json")
    require(sidecar == loads(attachment.sidecar(raw)), "changed construction history")
    return sidecar


def export(study, package):
    build = read(study)
    checks = read(package, "engineering.json")
    visual = read(package, "visual.json")
    inputs = read(package, "inputs.json")
    require(
        key(build) == checks["study_id"] and key(inputs) == build["parent"],
        "changed production inputs",
    )
    index = {
        "schema": "hexera/production/1",
        "study_id": key(build),
        "visual_status": visual["status"],
        "run_id": package.parent.name,
        "reviews": "reviews.json",
        "investigations": "investigations.json",
        "challenges": "challenges.json",
        "external_evidence": "qualification.json",
        "external_worksheet": "qualification.csv",
        "holdout": "Benchmark/benchmark.json",
        "port_search": "PortSearch/search.json",
        "port_transfer": "PortSearch/transfer.json",
        "plate_pilot": "PlatePilot/pilot.json",
        "plate_depth": "PlatePilot/depth.json",
        "false_clears": "Benchmark/misses.json",
        "focused_perception_passed": visual.get("perception", {}).get("passed_pairs"),
        "release_blockers": "findings.csv",
        "visual_controls_passed": visual.get("paired_controls_passed"),
        "visual_authority": "advisory only",
        "size_corners_mm": build["corners_mm"],
        "units": UNITS,
        **HOLD,
        "inputs": "inputs.json",
        "engineering": "engineering.json",
        "visual": "visual.json",
        "conflicts": "conflicts.json",
        "overview": "index.html",
        "designs": {},
        "verification": [],
    }
    for family, label in FAMILIES.items():
        name = family + "-nominal"
        folder = package / label
        case = build["cases"][name]
        view = visual["cases"][family]
        recipe = read(study / name, "recipe.json")
        product = read(study / name, "product.json")
        joint = read(study / (name + "-installed"), "joint.json")
        require(
            key(recipe) == product["recipe_id"]
            and key(product) == case["stock"]["product_id"] == joint["source_id"]
            and key(joint) == case["corners"]["nominal"]["source_id"],
            "changed construction source",
        )
        pair = read(study / "threaded" / ("pair-" + family), "pair.json")
        require(
            pair["dimensions"] == asdict(clamp.pair_for(joint)),
            "changed thread dimensions",
        )
        for kind in ("bolt", "nut"):
            require(
                attachment.digest(
                    critic._artifact(
                        study / "threaded" / ("pair-" + family),
                        kind + ".step",
                        32 * 1024**2,
                    )
                )
                == pair["exports"][kind],
                "changed thread source",
            )
        assembly = view["sha256"]
        inst = read(
            study / "threaded/nominal" / (name + "-installed"), "installation.json"
        )
        instances = placements(inst["signatures"])
        shaft, torque, axial, pcd = case["load"]
        info = {
            "case": name,
            "units": UNITS,
            **HOLD,
            "assembly_sha256": assembly,
            "solid_count": inst["solids"],
            "instances": instances,
            "design_inputs_not_ratings": {
                "shaft_mm": shaft,
                "torque_nm": torque,
                "axial_n": axial,
                "bolt_circle_mm": pcd,
            },
            "stack": joint["assumptions"],
            "thread": pair["dimensions"],
            "dimensions": recipe["dimensions"],
            "hardware_dimensions": joint["hardware_recipe"]["dimensions"],
            "finish_mm": {
                "lug_root_radius": lug_finish.ROOT,
                "lug_tip_chamfer": lug_finish.TIP,
                "pocket_mouth_chamfer": lug_finish.MOUTH,
                "pocket_floor_radius": lug_finish.FLOOR,
            },
            "coordinates": "Installed frame, +Z toward barrel, +X toward keeper. Apply translations to supplied exemplars without rotations.",
            "parts": {},
        }
        require(
            {v["file"] for v in instances.values()}
            == {k + ".step" for k in view["members"]}
            and len(instances) == inst["solids"],
            "incomplete placement map",
        )
        with (folder / "Placement-mm.csv").open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["instance", "file", "dx_mm", "dy_mm", "dz_mm"])
            for tag, row in instances.items():
                writer.writerow([tag, row["file"], *row["translation_mm"]])
        write(
            folder / "construction.json",
            {
                "scope": "Construction stock before circular finishes and thread replacement; not final STEP geometry.",
                "coupling": recipe,
                "hardware": joint["hardware_recipe"],
                "thread_master": pair,
            },
        )
        for part, member in view["members"].items():
            filename = part + ".step"
            require(
                attachment.digest(critic._artifact(folder, filename, 32 * 1024**2))
                == member["sha256"],
                "changed final part",
            )
            tags = [n for n, v in instances.items() if v["file"] == filename]
            meta = {
                **HOLD,
                **member,
                "file": filename,
                "units": UNITS,
                "assembly_sha256": assembly,
                "instances": tags,
                "quantity": len(tags),
                "center_mm": inst["signatures"][part][1:4],
                "source": "construction.json",
            }
            if part in ("bolt_0", "nut_0"):
                meta["synthetic_thread"] = pair["dimensions"]
            else:
                if part in ("plate", "upper_0"):
                    master = joint["master_ids"][
                        "plate" if part == "plate" else "washer"
                    ]
                    require(re.fullmatch("[0-9a-f]{64}", master), "invalid master ID")
                    source = study / master
                else:
                    source = study / name / part
                stock = stock_history(source)
                if part in product["members"]:
                    require(
                        stock["step_sha256"] == product["members"][part]["step_sha256"],
                        "changed stock",
                    )
                else:
                    require(
                        stock["step_sha256"]
                        == read(source, "evidence.json")["released_step_sha256"]
                        and math.isclose(
                            stock["history"]["measured_step"]["volume_mm3"],
                            joint["members"][part]["volume_mm3"],
                            rel_tol=1e-8,
                        ),
                        "changed hardware stock",
                    )
                meta["construction_stock_before_finishing_or_placement"] = stock
            if part in ("hub", "plate"):
                meta["finished_sections"] = checks["cases"][name]["corners"]["nominal"][
                    "evidence"
                ]["measured"]["finish"][part]
            write(folder / (filename + ".json"), meta)
            info["parts"][filename] = {
                **member,
                "quantity": len(tags),
                "metadata": filename + ".json",
            }
        write(folder / "assembly.step.json", info)
        index["designs"][label] = {
            "cad": label + "/assembly.step",
            "metadata": label + "/assembly.step.json",
            "recipe": label + "/construction.json",
            "bom": label + "/BOM.csv",
            "placements": label + "/Placement-mm.csv",
            "drawing": label + "/Plate.svg",
            "interfaces": label + "/interfaces.json",
            "stock_simulation": label + "/machining.json",
            "assembly_contact": label + "/assembly-contact.json",
            "counterexamples": label + "/counterexamples.json",
            "seating_experiment": label + "/Concept/taper.step",
            "shaft_overlap_check": label + "/Concept/probe.json",
            "dimensional_step_copies": [
                label + "/hub-pmi.step",
                label + "/plate-pmi.step",
            ],
            "concept_interfaces": label + "/Concept/interfaces.json",
            "unapproved_concept": label + "/Concept/candidate.step",
            "concept_metadata": label + "/Concept/candidate.step.json",
            "sha256": assembly,
            "solid_count": inst["solids"],
            "load": info["design_inputs_not_ratings"],
        }
        for setting in ("nominal", "short"):
            design = family + "-" + setting
            for kind, record in build["cases"][design]["corners"].items():
                src = study / "threaded" / kind / (design + "-installed")
                install = read(src, "installation.json")
                raw = critic._artifact(src, "assembly.step", 32 * 1024**2)
                digest = attachment.digest(raw)
                require(
                    key(install) == record["installation_id"]
                    and digest
                    == record["assembly_sha256"]
                    == install["sha256"]
                    == checks["cases"][design]["corners"][kind]["evidence"]["request"][
                        "sha256"
                    ],
                    "changed variant",
                )
                if setting == kind == "nominal":
                    require(
                        digest
                        == assembly
                        == attachment.digest((folder / "assembly.step").read_bytes()),
                        "changed nominal CAD",
                    )
                    path = folder / "assembly.step"
                else:
                    path = folder / "Verification" / f"{setting}-{kind}.step"
                    path.parent.mkdir(mode=0o700, exist_ok=True)
                    path.write_bytes(raw)
                    write(
                        path.with_suffix(".step.json"),
                        {
                            **HOLD,
                            "case": design,
                            "size_corner": kind,
                            "radius_delta_mm": build["corners_mm"][kind],
                            "units": UNITS,
                            "installation": install,
                        },
                    )
                index["verification"].append(
                    {
                        "case": design,
                        "size_corner": kind,
                        "cad": path.relative_to(package).as_posix(),
                        "sha256": digest,
                    }
                )
    write(package / "metadata.json", index)
