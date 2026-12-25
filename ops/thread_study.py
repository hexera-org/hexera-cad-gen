"""Rebuild threaded hardware separately from the frozen smooth cartridge study."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, critic, recipes, thread
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import bolted_cartridge
from .vehicle_checks import require

LIMIT = 32 * 1024**2


def signatures(joint):
    result = {}
    for name, member in joint["members"].items():
        matches = [
            s
            for s in joint["assembly"]["signatures"]
            if math.isclose(s[0], member["volume_mm3"], rel_tol=1e-7, abs_tol=1e-6)
            and (
                "center_mm" not in member
                or math.dist(s[1:4], member["center_mm"]) < 1e-5
            )
        ]
        require(len(matches) == 1, "ambiguous source body")
        result[name] = matches[0]
    require(
        len({key(v) for v in result.values()}) == len(result), "duplicate signature"
    )
    return result


def origins(joint, pair):
    dims = joint["hardware_recipe"]["dimensions"]
    require(
        all(
            dims[k] == getattr(pair, k)
            for k in ("length", "head", "shank", "flats", "nut")
        ),
        "different hardware dimensions",
    )
    require(
        3 <= len(joint["stations"]) <= 7 and dims["holes"] == len(joint["stations"]),
        "unexpected number of stations",
    )
    # A new bolt lies inside the previous smooth bolt envelope. Only the
    # nut adds material: its largest possible bore must remain inside the
    # washer ID, with the new nut top on the same seat as before.
    require(
        pair.major + pair.profile_error() < pair.shank
        and pair.major + pair.relief + pair.profile_error() < dims["inner"],
        "thread outside retained interfaces",
    )
    result = []
    for i, station in enumerate(joint["stations"]):
        x, y = station["xy_mm"]
        tip = joint["members"][f"bolt_{i}"]["bounds"][2]
        nut = joint["members"][f"nut_{i}"]
        require(
            math.dist(
                nut["bounds"][2::3],
                [tip + pair.projection, tip + pair.projection + pair.nut],
            )
            < 1e-5
            and abs(station["length_mm"] - pair.length) < 1e-5
            and abs(station["projection_mm"] - pair.projection) < 1e-5,
            "changed grip",
        )
        require(
            math.dist(joint["placements"][f"bolt_{i}"][1], [x, y, tip + pair.length])
            < 1e-5
            and math.dist(
                joint["placements"][f"nut_{i}"][1], [x, y, tip + pair.projection]
            )
            < 1e-5,
            "misplaced fastener",
        )
        require(
            abs(nut["bounds"][5] - joint["members"][f"lower_{i}"]["bounds"][2]) < 1e-5
            and abs(tip + pair.length - joint["members"][f"upper_{i}"]["bounds"][5])
            < 1e-5,
            "wrong seat planes",
        )
        result.append([x, y, tip])
    return result


def install(
    root, work, name, record, pair, masters, *, check_interlock=False, finish=None
):
    folder = root / name
    recipes.private(folder)
    joint = loads(critic._artifact(folder, "joint.json"))
    source = critic._artifact(folder, "assembly.step", LIMIT)
    require(
        key(joint) == record["joint_id"]
        and attachment.digest(source)
        == record["assembly_sha256"]
        == joint["assembly_sha256"],
        "changed source cartridge",
    )
    rows = signatures(joint)
    if finish is not None:
        source, rows = finish(joint, source, rows)
    inputs = {"source": source, **masters}
    request = {
        "dimensions": asdict(pair),
        "signatures": rows,
        "origins": origins(joint, pair),
        "hashes": {k: attachment.digest(v) for k, v in inputs.items()},
    }
    if check_interlock:
        request["check_interlock"] = True
    if finish is not None:
        request["return_signatures"] = True
    with TemporaryDirectory() as tmp:
        stage = Path(tmp)
        for k, v in inputs.items():
            (stage / (k + ".step")).write_bytes(v)
        data = thread._worker(
            stage, "cad.thread_install_worker", request, "installation.json"
        )
        raw = critic._artifact(stage, "threaded.step", LIMIT)
    require(
        data["sha256"] == attachment.digest(raw)
        and data["solids"] == record["members"]
        and len(data["stations"]) == record["stations"] == len(request["origins"]),
        "unbound installed pair",
    )
    seat = (
        math.sqrt(3) * pair.flats**2 / 2
        - math.pi * joint["hardware_recipe"]["dimensions"]["inner"] ** 2
    )
    for station in data["stations"]:
        if check_interlock:
            thread.validate_controls(pair, station["controls"])
        require(
            max(abs(station[k] - seat) for k in ("head_seat_mm2", "nut_seat_mm2"))
            < 1e-5,
            "changed bearing area",
        )
        for kind in thread.MEMBERS:
            require(
                [row["quarter"] for row in station[kind]] == [0, 1, 2, 3]
                and all(
                    abs(row["signed_lead_mm"] - pair.pitch * pair.hand) < 1e-6
                    and 0 <= row["max_error_mm"] < 1e-7 / 36
                    for row in station[kind]
                ),
                "unverified installed thread",
            )
    dest = work / name
    dest.mkdir(mode=0o700)
    (dest / "assembly.step").write_bytes(raw)
    (dest / "installation.json").write_bytes(attachment.encode(data))
    return {
        "source_id": key(joint),
        "installation_id": key(data),
        "assembly_sha256": data["sha256"],
        "stations": len(data["stations"]),
        "solids": data["solids"],
    }


def run(root, output, *, expected, replay=False):
    recipes.private(root)
    summary = loads(critic._artifact(root, "summary.json"))
    require(
        key(summary) == expected and summary["schema"] == bolted_cartridge.SCHEMA,
        "unexpected bolt study",
    )
    require(
        not output.resolve().is_relative_to(ROOT)
        and not output.resolve().is_relative_to(root.resolve()),
        "use a separate external directory",
    )
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("use a new thread study directory")
    names = {
        f"housing-{i}-{size}"
        for i in range(10)
        for size in ("nominal", "edit", "stress")
    }
    require(
        set(summary["cases"]) == names and not summary["skipped"],
        "incomplete hardware screen",
    )
    pair = thread.Pair()
    require(
        all(
            summary["stack"][k] == getattr(pair, k)
            for k in ("shank", "flats", "pitch", "head", "nut")
        ),
        "incompatible stack",
    )
    variants = {
        "right": pair,
        "left": replace(pair, hand=-1),
        "coarse": replace(pair, pitch=1.25, turns=7, depth=0.48),
    }
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        with ThreadPoolExecutor(max_workers=3) as pool:
            builds = {
                name: pool.submit(thread.run, work / name, spec)
                for name, spec in variants.items()
            }
            results = {k: v.result() for k, v in builds.items()}
            masters = {
                k: critic._artifact(work / "right", k + ".step") for k in thread.MEMBERS
            }
            jobs = {
                n: pool.submit(
                    install, root, work, n, summary["cases"][n], pair, masters
                )
                for n in sorted(names)
            }
            cases = {k: v.result() for k, v in jobs.items()}
        allowance = {"radial_error": 0.015, "lead_error": 0.01}
        report = {
            "schema": "threaded-cartridges/1",
            "parent_id": expected,
            "cases": cases,
            "pairs": results,
            "assumptions_mm": allowance,
            "allowance_screen": pair.clearance(**allowance),
            "manufacturing_qualified": False,
        }
        (work / "summary.json").write_bytes(attachment.encode(report))
        if replay:
            for path in work.rglob("*"):
                if path.is_file():
                    require(
                        path.read_bytes()
                        == critic._artifact(output, str(path.relative_to(work)), LIMIT),
                        "changed threaded study",
                    )
        else:
            work.rename(output)
    return {
        "study_id": key(report),
        "replayed": replay,
        "assemblies": len(cases),
        "stations": sum(c["stations"] for c in cases.values()),
        "solids": sum(c["solids"] for c in cases.values()),
        "pair_variants": len(results),
        "clearance_mm": results["right"]["distance_lower_mm"],
        "adjusted_mm": report["allowance_screen"]["distance_lower_mm"],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--expected", required=True)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
