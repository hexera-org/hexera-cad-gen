"""Repeat the drive tests and install the proposed flange on each source setting."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import (
    attachment,
    coupling,
    coupling_check,
    critic,
    face_drive,
    fastener,
    flange_joint,
    placement,
    product,
    recipes,
)
from data_gen.cad.benchmark import ERRORS
from data_gen.strict import key, loads

from . import (
    bolted_cartridge,
    coupling_pilot,
    flange_access,
    flange_pilot,
    keeper_margin,
)
from .vehicle_checks import require


def library(work, parts):
    masters = {}
    for recipe in parts:
        for member in product.expand(recipe).values():
            digest = key(member)
            if digest not in masters:
                folder = work / digest
                product.build(folder, *member)
                masters[digest] = critic._artifact(folder, "model.step")

    @lru_cache(maxsize=300)
    def install(digest, offset):
        frame = placement.frame(
            {"axis": [0, 0, 1], "angle_deg": 0, "offset_mm": list(offset)}, {}
        )
        return placement.install(masters[digest], [frame])

    return install


def assemble(folder, dest, report, hardware, install):
    p, s, recipe = hardware
    ids = {k: key(v) for k, v in product.expand(recipe).items()}
    layout, seats = fastener.layout(p, s)
    rows = dict(report["members"])
    solids = {k: critic._artifact(folder, k + "/model.step") for k in rows}
    for name, (kind, offset) in layout.items():
        raw, placed = install(ids[kind], tuple(offset))
        rows[name] = {**placed["facts"], "step_sha256": placed["step_sha256"]}
        solids[name] = raw
    bearing = [
        ("hub" if a == "housing" else a, "hub" if b == "housing" else b, z, area)
        for a, b, z, area in seats
    ]
    dest.mkdir(mode=0o700)
    assembly = product.assemble(dest, rows, solids=solids, bearing_seats=bearing)
    stations = bolted_cartridge.check_stack(assembly, rows, p, s, housing="hub")
    points = [r["xy_mm"] for r in stations]
    joint = {
        "assembly": assembly,
        "members": rows,
        "hardware_recipe": recipe,
        "master_ids": ids,
        "placements": layout,
        "stack": fastener.plan(p, s),
        "assumptions": asdict(s),
        "stations": stations,
        "assembly_sha256": assembly["assembly_sha256"],
        "source_id": key(report),
        "manufacturing_qualified": False,
        "release": "HOLD",
    }
    joint["access"] = flange_access.inspect(
        dest, joint, points, p.top, s.plate, washer=s.washer
    )
    (dest / "joint.json").write_bytes(attachment.encode(joint))
    return {
        "joint_id": key(joint),
        "members": len(rows),
        "pairs": len(assembly["pairs"]),
        "seats": sum("seat" in row for row in assembly["pairs"]),
        "stations": len(stations),
        "blocked": joint["access"]["blocked"],
        "assembly_sha256": joint["assembly_sha256"],
    }


def trial(
    work,
    name,
    load,
    dims,
    edit,
    hardware,
    change,
    install,
    original=None,
    *,
    lugs=False,
    keeper_gap=0.5,
):
    stage = "build"
    result = {"release": "HOLD", "manufacturing_qualified": False}
    try:
        folder = work / name
        recipe = coupling.recipe(dims, load[0], load[3], keeper_gap=keeper_gap)
        flange_joint.rotate_pattern(recipe, "hub", edit["phase"])
        relieved = "lug_inset" in hardware[-1]["dimensions"]
        profile = face_drive.Profile.read(hardware[-1]["dimensions"])
        if lugs:
            face_drive.features(recipe, "hub", relieved=relieved, profile=profile)
        result.update(
            product.run(
                folder,
                recipe,
                overrides={"height": dims["height"] + change} if change else {},
            )
        )
        del result["replayed"]
        stage = "protected members"
        report = loads(critic._artifact(folder, "product.json"))
        if original is not None:
            require(
                all(
                    report["members"][k] == original["members"][k]
                    for k in ("shaft", "pin", "keeper")
                ),
                "changed protected part",
            )
        stage = "drive audit"
        audit = coupling_check.audit(
            folder,
            result["product_id"],
            dims,
            load,
            change,
            coupling_pilot.plan()["controls"],
            keeper_gap=keeper_gap,
            phase=edit["phase"],
            lugs=lugs,
            relieved=relieved,
            profile=profile,
        )
        extra = keeper_margin.challenge(
            folder,
            {**audit, "product_id": result["product_id"]},
            dims,
            load,
            change,
            phase=edit["phase"],
            lugs=lugs,
            relieved=relieved,
            profile=profile,
            extra_loss_mm=0.05 if lugs else 0,
            keeper_gap=keeper_gap,
        )
        result.update(drive=audit, keeper=extra)
        failures = list(audit["failures"])
        if not extra["meets_shift_control"]:
            failures.append("keeper_play")
        stage = "hardware"
        joint = assemble(
            folder, work / (name + "-installed"), report, hardware, install
        )
        if joint["blocked"]:
            failures.append("socket")
        return {
            **result,
            "joint": joint,
            "failures": failures,
            "status": "reject" if failures else "pass",
        }
    except ERRORS as exc:
        return {
            **result,
            "status": "unverified",
            "stage": stage,
            "failures": [
                str(exc)[:100] if isinstance(exc, ValueError) else type(exc).__name__
            ],
        }


def publish(work, root, summary, replay):
    (work / "summary.json").write_bytes(attachment.encode(summary))
    if not replay:
        work.rename(root)
        return
    for path in work.rglob("*"):
        if path.is_file() and (
            path.relative_to(work).parts[0] == "threaded"
            or path.name
            in (
                "summary.json",
                "product.json",
                "recipe.json",
                "model.step",
                "model.step.json",
                "assembly.step",
                "joint.json",
                "plate.svg",
                "parts.csv",
            )
        ):
            relative = str(path.relative_to(work))
            actual = path.read_bytes()
            saved = critic._artifact(root, relative, 32 * 1024**2)
            if actual != saved:
                raise ValueError(
                    f"changed installed evidence: {root.name}/{relative} "
                    f"({attachment.digest(saved)} vs {attachment.digest(actual)})"
                )


def run(campaign, margin, access, output, *, replay=False):
    parents, review, checks = flange_access.parents(campaign, margin)
    calls = flange_pilot.restore(campaign, margin, access, output)
    root = output / "flange-review"
    if replay:
        recipes.private(root)
    elif root.exists() or root.is_symlink():
        raise ValueError("new review required")
    designs = {}
    cases = {}
    for i, (old, call) in enumerate(zip(parents, calls, strict=True)):
        load = coupling_pilot.LOADS[i % 4]
        edit = call["answer"]
        try:
            require(call["provider_status"] == "completed", "incomplete response")
            dims = flange_joint.revise(old["answer"], edit, load[0], load[3])
            hardware = flange_joint.hardware(dims, edit, load[0], load[3])
            designs[i] = (load, dims, edit, hardware)
        except ValueError as exc:
            for label in ("nominal", "short"):
                cases[f"{i:02}-{label}"] = {
                    "status": "invalid",
                    "failures": [str(exc)[:100]],
                }
    with TemporaryDirectory(dir=output) as tmp:
        work = Path(tmp)
        install = library(work, [v[-1][-1] for v in designs.values()])
        jobs = {}
        with ThreadPoolExecutor(max_workers=3) as pool:
            for i, design in designs.items():
                for label, change in [("nominal", 0), ("short", -2)]:
                    name = f"{i:02}-{label}"
                    source = campaign / "review"
                    original = loads(critic._artifact(source / name, "product.json"))
                    prior = loads(critic._artifact(source, name + ".json"))
                    require(
                        key(prior) == review["cases"][name]
                        and key(original)
                        == prior["product_id"]
                        == checks["cases"][name]["product_id"],
                        "wrong parent",
                    )
                    jobs[name] = pool.submit(
                        trial, work, name, *design, change, install, original
                    )
        cases.update({k: v.result() for k, v in jobs.items()})
        passed = [
            i
            for i in range(16)
            if i in checks["paired"]
            and all(
                cases[f"{i:02}-{k}"]["status"] == "pass" for k in ("nominal", "short")
            )
        ]
        summary = {
            "schema": flange_pilot.SCHEMA,
            "calls_id": key(calls),
            "access_id": flange_pilot.ACCESS,
            "cases": cases,
            "paired": passed,
            "release": "HOLD",
            "manufacturing_qualified": False,
        }
        publish(work, root, summary, replay)
    return {
        "review_id": key(summary),
        "paired": passed,
        "installed": sum("joint" in v for v in cases.values()),
        "replayed": replay,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for k in ("campaign", "margin", "access", "output"):
        parser.add_argument(k, type=Path)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
