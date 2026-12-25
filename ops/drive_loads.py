"""Offline structural screen of the original measured scale/1 drive submissions."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import (
    attachment,
    critic,
    fourbar,
    link_loads,
    link_sections,
    linkage,
    recipes,
)
from data_gen.isolation import ROOT
from data_gen.program import identifier
from data_gen.strict import key, loads

from . import autodrive_checks, scale_pilot
from .vehicle_checks import require

POLICY = link_loads.Policy()
SCHEMA = "drive-loads/1"


def load_plan(policy=POLICY, *, inset=6):
    return {
        "schema": SCHEMA,
        "policy": asdict(policy),
        "load": "reversing tangential force at the measured output bore",
        "end_exclusion_mm": inset,
        "end_condition": "pinned rod, K=1",
        "acceptance": "all sampled checks at both original settings, per force",
        "manufacturing_qualified": False,
    }


def inputs(root, expected):
    recipes.private(root)
    summary = loads(critic._artifact(root, "summary.json"))
    require(
        expected == key(summary) and len(summary["review_ids"]) == scale_pilot.ROUNDS,
        "unexpected scale summary",
    )
    seen = set()
    for i, digest in enumerate(summary["review_ids"]):
        calls = scale_pilot.restore(root, i, seen)
        (entry,) = [c for c in calls if c["case"] == ["drive", i]]
        folder = root / str(i) / "cad"
        recipes.private(folder)
        report = loads(critic._artifact(folder, "review.json"))
        require(
            key(report) == digest
            and report["calls_id"] == key(calls)
            and report["plan_id"] == key(scale_pilot.plan()),
            "unbound drive review",
        )
        for label in ("nominal", "edit"):
            name = "drive-" + label
            yield f"{i}-{label}", folder / name, report["cases"][name], entry["answer"]


def geometry(folder, case, answer):
    recipes.private(folder)
    report = loads(critic._artifact(folder, "product.json"))
    require(
        key(report) == case["product_id"]
        and report["recipe_id"]
        == key(answer)
        == key(loads(critic._artifact(folder, "recipe.json")))
        and not report["frames"],
        "unbound cassette",
    )
    motion = report["motion"]
    rule = motion["contract"]
    require(
        rule["kind"] == "fourbar"
        and not rule["drive_pins"]
        and len(rule["pivots"]) == 4,
        "unsupported drive",
    )
    for filename, pose in zip(
        ("assembly.step", "limit-0.step", "limit-1.step"),
        [report["assembly"], *motion["limits"]],
        strict=True,
    ):
        require(
            attachment.digest(critic._artifact(folder, filename, 32 * 1024**2))
            == pose["assembly_sha256"],
            "changed assembly STEP",
        )
    require(
        attachment.digest(critic._artifact(folder, "paths.json", 32 * 1024**2))
        == motion["paths_sha256"],
        "changed motion evidence",
    )
    axes, lands = linkage.measured_axes(report["assembly"]["walls"], rule["pivots"])
    metrics = fourbar.analyze(
        axes, rule["limits_deg"], rule["minimum_transmission_deg"]
    )
    require(
        key(metrics) == key(motion["metrics"])
        and key(lands) == key(motion["journals"])
        and len(lands) == 8,
        "changed joint geometry",
    )
    attachment_xy = autodrive_checks.attachment_travel(report, axes[3][0])[0]
    pins = []
    for i, pivot in enumerate(rule["pivots"]):
        pair = lands[2 * i : 2 * i + 2]
        widths = {
            spec[0]: land["minimum_overlap_mm"]
            for spec, land in zip(pivot["bearings"], pair, strict=True)
        }
        require(
            set(widths)
            == {autodrive_checks.PLATES[i], autodrive_checks.PLATES[(i + 1) % 4]}
            and pair[0]["shaft"] == pair[1]["shaft"],
            "unexpected journal pair",
        )
        pins.append(
            {
                "name": pivot["shaft"],
                "diameter_mm": 2 * pair[0]["shaft"]["radius_mm"],
                "lands_mm": widths,
            }
        )
    return report, metrics, pins, attachment_xy


def analyze(folder, case, answer, policy, *, inset=6):
    report, metrics, pins, output = geometry(folder, case, answer)
    raw = {}
    masses = {}
    for name, row in report["members"].items():
        data = critic._artifact(folder, identifier(name) + "/model.step")
        require(attachment.digest(data) == row["step_sha256"], "changed load member")
        facts = attachment.extract(data)[1]["measured_step"]
        require(
            facts["volume_mm3"] == row["volume_mm3"]
            and facts["bounds"] == row["bounds"],
            "unbound material volume",
        )
        density = (
            policy.plate_density_g_cm3
            if name in autodrive_checks.PLATES
            else policy.pin_density_g_cm3
        )
        masses[name] = density * facts["volume_mm3"] / 1000
        raw[name] = data
    a, b, c, d = metrics["axes_mm"]
    # Treat the horn as two branches only when each transverse cut leaves
    # the other attachment on the pivot side of the free body.
    v, w = complex(*c) - complex(*d), complex(*output) - complex(*d)
    require(
        max((v.conjugate() * w).real / abs(u) for u in (v, w)) < inset,
        "overlapping horn branches",
    )
    sections = {}
    for name, start, end in [
        ("lever", a, b),
        ("rod", b, c),
        ("horn", d, c),
        ("output", d, output),
    ]:
        plate = "horn" if name == "output" else name
        sections[name] = link_sections.scan(
            raw[plate],
            start,
            end,
            report["members"][plate]["bounds"],
            policy.stations,
            inset=inset,
        )
        if name != "output":
            mid = sections[name][policy.stations // 2]
            original = case["audit"]["sections"][name]
            require(
                abs(mid["area_mm2"] - original["area_mm2"]) < 1e-5
                and abs(mid["iz_mm4"] - original["in_plane_bending_i_mm4"]) < 1e-5,
                "midpoint mismatch",
            )
    ground = report["motion"]["contract"]["groups"]["ground"]
    return {
        "product_id": case["product_id"],
        "sections": sections,
        "pins": pins,
        "metrics": metrics,
        "output_mm": output,
        "member_mass_g": masses,
        "moving_mass_g": math.fsum(
            value for name, value in masses.items() if name not in ground
        ),
        "total_mass_g": math.fsum(masses.values()),
        **link_loads.screen(metrics, output, sections, pins, policy),
    }


def summarize(rows, policy=POLICY):
    result = {}
    for i in range(scale_pilot.ROUNDS):
        pair = [rows[f"{i}-{label}"] for label in ("nominal", "edit")]
        if not all("screen_limit_n" in r for r in pair):
            result[str(i)] = {"status": "not_screened"}
            continue
        worst = min(pair, key=lambda r: r["screen_limit_n"])
        result[str(i)] = {
            "status": "screened",
            "limit_n": worst["screen_limit_n"],
            "mode": worst["limiting_mode"],
            "max_moving_mass_g": max(r["moving_mass_g"] for r in pair),
            "passed_n": [
                force
                for j, force in enumerate(policy.forces_n)
                if all(r["cases"][j]["status"] == "pass" for r in pair)
            ],
        }
    return result


def run(root, output, *, expected, replay=False, refined=False, near_pivot=False):
    require(not near_pivot or refined, "near-pivot sensitivity requires refined grid")
    inset = 5.5 if near_pivot else 6
    policy = replace(POLICY, stations=65, intervals=400) if refined else POLICY
    require(
        not output.resolve().is_relative_to(root.resolve())
        and not output.resolve().is_relative_to(ROOT),
        "use a separate external directory",
    )
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("use a new load study directory")
    rows = {}
    jobs = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for name, folder, case, answer in inputs(root, expected):
            if case["status"] != "pass":
                rows[name] = {"excluded": case["status"]}
            else:
                jobs[name] = pool.submit(
                    analyze, folder, case, answer, policy, inset=inset
                )
    rows.update({n: job.result() for n, job in jobs.items()})
    summary = summarize(rows, policy)
    result = {
        "plan": load_plan(policy, inset=inset),
        "parent_id": expected,
        "cases": {n: key(r) for n, r in rows.items()},
        "submissions": summary,
    }
    with TemporaryDirectory(dir=output.parent) as tmp:
        for n, item in {**rows, "summary": result}.items():
            filename = n + ".json"
            raw = attachment.encode(item)
            if replay:
                require(
                    raw == critic._artifact(output, filename), "changed load evidence"
                )
            else:
                (Path(tmp) / filename).write_bytes(raw)
        if not replay:
            Path(tmp).rename(output)
    return {
        "study_id": key(result),
        "settings": len(jobs),
        "submissions": len(summary),
        "paired_passes": {
            str(f): sum(f in row.get("passed_n", []) for row in summary.values())
            for f in policy.forces_n
        },
        "replayed": replay,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--expected", required=True)
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--refined", action="store_true")
    parser.add_argument("--near-pivot", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
