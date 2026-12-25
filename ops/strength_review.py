"""Compare both heights and load policies on the same selected STEP assemblies."""

import argparse
import json
from pathlib import Path

from data_gen.cad import attachment, critic, flank_contact, joint_strength, recipes
from data_gen.isolation import ROOT
from data_gen.strict import key

from . import coupling_pilot, flange_access, grip_study, strength_study
from .strength_study import read
from .vehicle_checks import require


def intersect(ratings):
    require(
        set(ratings)
        == {f"{s}-{p}" for s in ("nominal", "short") for p in ("base", "adverse")},
        "incomplete paired review",
    )
    low = max(v["minimum_target_per_bolt_n"] for v in ratings.values())
    high = min(v["maximum_target_per_bolt_n"] for v in ratings.values())
    return {
        "width_n": high - low,
        "paired": low <= high
        and all(v["status"] == "feasible" for v in ratings.values()),
    }


def review(study, grip, light, *, expected):
    roots = {"study": study, "grip": grip, "light": light}
    reports = {}
    for name, folder in roots.items():
        recipes.private(folder)
        reports[name] = read(folder)
        require(key(reports[name]) == expected[name], "unexpected study identity")
    first = reports["study"]
    require(
        first["parent"] == strength_study.BARREL
        and first["schema"] == "joint-strength/1"
        and reports["grip"]["schema"] == "grip-study/1"
        and reports["light"]["schema"] == "light-strength/1"
        and reports["grip"]["parent"] == reports["light"]["parent"] == expected["study"]
        and reports["grip"]["before"] == reports["light"]["before"]
        and reports["grip"]["unchanged"] == reports["light"]["unchanged"],
        "inconsistent parent selection",
    )
    policies = {
        k: joint_strength.Policy(**read(ROOT / "examples", f"joint-{p}.json"))
        for k, p in (("base", "strength"), ("adverse", "adverse"))
    }
    designs = {}
    for index in range(16):
        i = f"{index:02}"
        load = coupling_pilot.LOADS[index % 4]
        selected = [name for name in ("light", "grip") if i in reports[name]["designs"]]
        if index in reports["grip"]["unchanged"]:
            selected.append("study")
        require(len(selected) == 1, "ambiguous or missing selection")
        stage = selected[0]
        if stage == "study":
            folder = study
            smooth = first
            require(index in first["repaired"], "missing strength case")
        else:
            folder = roots[stage] / i
            smooth = read(folder)
            choice = reports[stage]["designs"][i]
            require(
                key(smooth) == choice["id"] and choice["paired"],
                "unverified grip alternative",
            )
        threaded = read(folder / "threaded")
        require(key(threaded) == smooth["threaded_id"], "changed thread study")
        ratings, settings = {}, {}
        identities = set()
        for label in ("nominal", "short"):
            name = f"{i}-{label}" if stage == "study" else label
            case = smooth["cases"][name]
            record = threaded["cases"][name]
            extra = case["extra_loss"] if stage == "study" else choice["checks"][label]
            require(
                case["status"] == "pass"
                and record["status"] == "screen_pass"
                and not record["failures"]
                and extra["meets_shift_control"]
                and extra["product_id"] == case["product_id"],
                "missing paired drive pass",
            )
            installed = folder / (name + "-installed")
            joint = read(installed, "joint.json")
            product = read(folder / name, "product.json")
            recipe = read(folder / name, "recipe.json")
            require(
                key(product) == case["product_id"]
                and key(recipe) == product["recipe_id"]
                and product["overrides"]
                == (
                    {}
                    if label == "nominal"
                    else {"height": recipe["dimensions"]["height"] - 2}
                ),
                "wrong height setting",
            )
            identities.add((product["recipe_id"], key(joint["hardware_recipe"])))
            access = joint["access"]
            request = access["request"]
            for station in range(record["stations"]):
                upper = joint["members"][f"upper_{station}"]["bounds"][5]
                lower = joint["members"][f"lower_{station}"]["bounds"][2]
                require(
                    abs(request["upper"] - upper - 0.02) < 1e-5
                    and abs(request["lower"] - lower + 0.02) < 1e-5,
                    "incorrect socket approach plane",
                )
            require(
                key(joint) == case["joint"]["joint_id"] == record["source_id"]
                and joint["source_id"] == case["product_id"]
                and attachment.digest(critic._artifact(installed, "assembly.step"))
                == access["request"]["sha256"]
                == joint["assembly_sha256"]
                and not flange_access.verify(access["request"], access["measurements"]),
                "invalid socket check",
            )
            for mode, policy in policies.items():
                rating = grip_study.rate(folder, name, record, load, policy)
                ratings[label + "-" + mode] = rating
                if mode == ("base" if stage == "study" else "adverse"):
                    require(
                        rating == record["strength"], "changed strength calculation"
                    )
            settings[label] = {
                "take_up": flank_contact.check(
                    folder / "threaded" / (name + "-installed"),
                    joint,
                    record["assembly_sha256"],
                ),
                "name": name,
                "stations": record["stations"],
                "assembly_sha256": record["assembly_sha256"],
                "joint_id": record["source_id"],
                "keeper_overlap_mm3": extra["results"][-1]["overlap_mm3"],
            }
        require(len(identities) == 1, "mixed paired geometries")
        designs[i] = {
            "stage": stage,
            "settings": settings,
            "ratings": ratings,
            **intersect(ratings),
        }
    return {
        "schema": "paired-strength/1",
        "studies": expected,
        "designs": designs,
        "paired": [i for i, row in designs.items() if row["paired"]],
        "release": "HOLD",
        "manufacturing_qualified": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    names = ("study", "grip", "light")
    for name in names:
        parser.add_argument(name, type=Path)
    parser.add_argument("--expected", nargs=3, required=True)
    args = vars(parser.parse_args())
    args["expected"] = dict(zip(names, args["expected"], strict=True))
    print(json.dumps(review(**args), sort_keys=True, allow_nan=False))
