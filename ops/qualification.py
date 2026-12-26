"""Revision-specific external evidence requests, not authorization or fabricated results."""

import csv

from data_gen.cad import attachment, critic
from data_gen.strict import key

from .production_metadata import HOLD, write
from .strength_study import read
from .vehicle_checks import require


def requests(label, revision, digest, load):
    common = [
        (
            "independent review",
            "Independent design review, material and tolerance basis, signed disposition of each finding.",
        ),
        (
            "metrology",
            "Traceable dimensions and uncertainty, datum scheme, inspected pilot, cross-bore position, pin and lug fits.",
        ),
        (
            "CAM",
            "Machine-specific setup, fixture, cutter and holder sweeps, residual stock and inspection report.",
        ),
        (
            "service",
            "Witnessed unloaded installation and removal with actual tools, retention and unexpected escape checks.",
        ),
    ]
    if revision == "taper study":
        common.append(
            (
                "seating",
                "Independent contact and reaming review; resolve point/Boolean disputes and running-fit conflict. Not an assembly.",
            )
        )
    else:
        common.extend(
            [
                (
                    "reversal",
                    "Independent whole-drive reversal at both size limits, both torque directions; include measurement uncertainty.",
                ),
                (
                    "structure",
                    "Correlate preload, contact, strain and displacement against validated analysis. Retain one-lug case.",
                ),
                (
                    "durability",
                    "Approve service spectrum, cycle count, material and safety margins before fatigue testing. Record wear, damage and residual retention.",
                ),
            ]
        )
    for category, request in common:
        yield {
            "design": label,
            "revision": revision,
            "step_sha256": digest,
            "category": category,
            "request": request,
            "maximum_deg": 0.5 if category == "reversal" else None,
            "design_inputs_not_ratings": load,
            "status": "evidence required",
            "release": "HOLD",
        }


def plan(package, index, findings):
    tasks = []
    for label, design in index["designs"].items():
        for revision, field in [
            ("nominal", "cad"),
            ("service concept", "unapproved_concept"),
            ("taper study", "seating_experiment"),
        ]:
            name = design[field]
            digest = attachment.digest(critic._artifact(package, name, 32 * 1024**2))
            meta = read(package, name + ".json")
            require(
                digest == (meta.get("sha256") or meta["assembly_sha256"])
                and meta["release"] == "HOLD"
                and meta["manufacturing_qualified"] is False,
                "unbound qualification target",
            )
            if revision != "nominal":
                require(meta["promoted"] is False, "unexpected promotion")
            for row in requests(label, revision, digest, design["load"]):
                row["cad"] = name
                row["id"] = key(row)
                tasks.append(row)
    require(
        tasks and len({row["id"] for row in tasks}) == len(tasks),
        "duplicate qualification target",
    )
    return {
        "schema": "hexera/external-evidence/1",
        "study_id": index["study_id"],
        "findings_id": key(findings),
        "requests": tasks,
        "independent_reviews_completed": 0,
        "physical_tests_completed": 0,
        "scope": "External evidence requests only. Do not manufacture, load or test from this file. A separate approved protocol is required.",
        **HOLD,
    }


def export(package, index, findings):
    result = plan(package, index, findings)
    write(package / "qualification.json", result)
    with (package / "qualification.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        fields = [
            "id",
            "design",
            "revision",
            "step_sha256",
            "category",
            "request",
            "maximum_deg",
            "status",
            "release",
        ]
        writer.writerow(
            fields
            + [
                "reviewer",
                "instrument_or_protocol",
                "uncertainty",
                "evidence_reference",
                "disposition",
            ]
        )
        for row in result["requests"]:
            writer.writerow([row[k] for k in fields] + [""] * 5)
    require(read(package, "qualification.json") == result, "changed handoff")
    return key(result)
