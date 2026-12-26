"""Independent evidence checks for production. No majority voting or release override."""

import csv
import re
from collections import Counter

import numpy as np

from data_gen.cad import attachment, critic
from data_gen.cad.assembly_scene_worker import COLORS
from data_gen.strict import key

from . import assembly_specialists as specialists
from . import assembly_vision as av
from . import local_vision as lv
from . import production_metadata, service_revision
from .strength_study import read
from .vehicle_checks import require


def digest(folder, file):
    return attachment.digest(critic._artifact(folder, file, 32 * 1024**2))


def inventory(folder, expected):
    assembly = read(folder, "assembly.step.json")
    rows = assembly["instances"]
    require(
        assembly["assembly_sha256"] == expected == digest(folder, "assembly.step")
        and assembly["release"] == "HOLD",
        "assembly mismatch",
    )
    with (folder / "Placement-mm.csv").open() as stream:
        placed = list(csv.DictReader(stream))
    require(
        len(placed) == len(rows) == assembly["solid_count"]
        and {r["instance"] for r in placed} == rows.keys(),
        "placement count mismatch",
    )
    for line in placed:
        row = rows[line["instance"]]
        require(
            row["file"] == line["file"]
            and row["translation_mm"]
            == [float(line[k]) for k in ("dx_mm", "dy_mm", "dz_mm")],
            "placement mismatch",
        )
    quantities = Counter(r["file"] for r in rows.values())
    require(quantities.keys() == assembly["parts"].keys(), "missing exemplar")
    for name, part in assembly["parts"].items():
        meta = read(folder, name + ".json")
        require(
            meta["sha256"] == part["sha256"] == digest(folder, name)
            and meta["assembly_sha256"] == expected
            and meta["file"] == name
            and meta["quantity"] == part["quantity"] == quantities[name]
            and sorted(meta["instances"])
            == sorted(k for k, v in rows.items() if v["file"] == name),
            "part mismatch",
        )
    with (folder / "BOM.csv").open() as stream:
        bom = list(csv.DictReader(stream))
    suffix = {
        "screw envelope": "bolt_0",
        "nut envelope": "nut_0",
        "bearing ring": "upper_0",
    }
    counts = {
        next((v for k, v in suffix.items() if r["item"].endswith(k)), r["item"])
        + ".step": int(r["quantity"])
        for r in bom
    }
    require(
        counts == quantities
        and len(counts) == len(bom)
        and all(r["release"] == "HOLD" for r in bom),
        "inconsistent BOM",
    )
    return {"placements": len(rows), "exemplars": len(counts), "bom_matches": True}


def trace(package, visual):
    require(
        visual["family_order"] == list(av.FAMILIES)
        and set(visual["specialists"]) == specialists.ROLES.keys()
        and set(visual["trials"]) == specialists.CONTROLS.keys(),
        "missing inspections",
    )
    lv.validate_batch(visual["controls"], *lv._colors())
    samples = {}
    coverage = {}
    for i, (family, label) in enumerate(av.FAMILIES.items()):
        ctx = visual["cases"][family]
        folder = package / label
        views = list(ctx["views"])
        for trial in visual["trials"].values():
            views.append(trial["controls"][i])
        for session in visual["specialists"].values():
            views.extend(session["sessions"][family]["views"])
        coverage[label] = {}
        for view in views:
            stem = view["image"]
            raw = critic._artifact(folder, stem + ".png")
            require(
                attachment.digest(raw) == view["sha256"], "changed inspection panel"
            )
            samples[view["sha256"]] = av.pixels(raw)
            if view["tool"] == "camera":
                report = read(folder, stem + ".json")
                require(
                    report["png_sha256"] == view["sha256"]
                    and report["step_sha256"]
                    == view["step_sha256"]
                    == digest(folder, view["part"] + ".step")
                    and report["camera"] == view["camera"],
                    "unbound camera",
                )
                coverage[label][stem] = {
                    k: report["coverage"][k]
                    for k in (
                        "resolved_faces",
                        "total_faces",
                        "weak_count",
                        "unseen_count",
                    )
                }
            else:
                require(view["step_sha256"] == ctx["sha256"], "unbound section")

    def verify(batch):
        lv.validate_batch(
            batch,
            np.stack([samples[h] for h in batch["images"]]),
            batch["questions"],
            "ABC",
        )

    require(len(visual["turns"]) == 6, "missing visual turns")
    for turn, idx in zip(visual["turns"], (0, 1, 1, 2, 3, 4), strict=True):
        require(
            turn["images"]
            == [visual["cases"][f]["views"][idx]["sha256"] for f in av.FAMILIES],
            "wrong turn image",
        )
        verify(turn)
    for role, session in visual["specialists"].items():
        which, part, brief, question = specialists.ROLES[role]
        require(
            session["interface"] == which
            and session["sessions"].keys() == av.FAMILIES.keys(),
            "unexpected session",
        )
        for i, f in enumerate(av.FAMILIES):
            start = specialists.section(visual["cases"][f], which)
            first, second = session["sessions"][f]["views"]
            require(
                first["part"] == part
                and session["navigation"]["images"][i] == start["sha256"]
                and session["navigation"]["questions"][i].startswith(brief),
                "wrong specialist input",
            )
            for tag, view in [("observation", first), ("followup", second)]:
                prompt = (
                    av.QUESTIONS["lug"]
                    if view["tool"] == "section"
                    else question + " A: yes. B: no. C: unclear."
                )
                require(
                    session[tag]["images"][i] == view["sha256"]
                    and session[tag]["questions"][i] == prompt,
                    "wrong observation binding",
                )
        for name in ("navigation", "observation", "followup"):
            verify(session[name])
    passed = 0
    witnesses = {}
    for which, trial in visual["trials"].items():
        batch = trial["batch"]
        verify(batch)
        for i, f in enumerate(av.FAMILIES):
            original = specialists.section(visual["cases"][f], which)
            control = trial["controls"][i]
            if which == "lug":
                require(
                    control["overlay_sha256"]
                    == digest(package / av.FAMILIES[f], "control-overlap.png")
                    and control["overlap_pixels"] > 0,
                    "unverified overlap rendering",
                )
            hashes = [original["sha256"], control["sha256"]]
            require(
                control["control"]
                and hashes == batch["images"][2 * i : 2 * i + 2]
                and hashes[0] != hashes[1]
                and batch["questions"][2 * i : 2 * i + 2] == [av.QUESTIONS[which]] * 2,
                "invalid control pair",
            )
            scores = specialists.compare(*batch["predictions"][2 * i : 2 * i + 2])
            require(scores == trial["results"][f], "changed trial score")
            passed += scores["discriminated"]
            pair = [pixel_witness(which, samples[h]) for h in hashes]
            require(
                [row["positive"] for row in pair] == [True, False],
                "unresolved section control",
            )
            witnesses[f + "-" + which] = pair
    require(passed == visual["paired_controls_passed"], "inconsistent trial tally")
    from . import perception

    return {
        "camera_coverage": coverage,
        "paired_model_controls": passed,
        "literal_controls": perception.verify(package, visual),
        "section_witnesses": witnesses,
        "status": "advisory only",
        "model": visual["model"],
    }


def pixel_witness(which, rgb):
    """Independent categorical section checks, not a trained score or metrology."""

    def mask(name):
        return np.all(rgb == COLORS[name], axis=2)

    center = len(rgb) // 2
    if which == "shaft":
        count = int(mask("pin")[center, center - 12 : center + 12].sum())
        return {"center_pin_pixels": count, "positive": count == 24}
    if which == "keeper":
        wire = mask("keeper")
        height = int(np.ptp(np.where(wire)[0]))
        middle = int(wire[:, center].sum())
        return {
            "wire_span_px": height,
            "wire_thickness_px": middle,
            "positive": height > 2 * middle > 0,
        }
    tip = np.flatnonzero(mask("hub")[:, center])[-1]
    floor = np.flatnonzero(mask("plate")[:, center])[0]
    gap = int(floor - tip - 1)
    return {"floor_gap_px": gap, "positive": gap > 1}


def check_candidate(folder, source, dims, nominal):
    meta = read(folder, "candidate.step.json")
    req = meta["reinspection_request"]
    report = meta["reinspection"]
    require(
        meta["sha256"] == req["sha256"] == digest(folder, "candidate.step")
        and meta["section"]["sha256"] == digest(folder, "keeper.png")
        and meta["source_sha256"] == source
        and meta["promoted"] is False
        and meta["release"] == "HOLD",
        "concept mismatch",
    )
    require(
        key(req) == report["request_id"]
        and service_revision.plan(dims, nominal["process"]) == meta["request"]
        and service_revision.assess(report, meta["request"], dims["shaft"])
        == meta["assessment"],
        "stale reinspection",
    )
    return meta["assessment"]


def run(package, checks, visual):
    from . import (
        bore_benchmark,
        counterexamples,
        investigation,
        plate_depth,
        plate_pilot,
        port_search,
        port_transfer,
        port_witness,
        shop_review,
        taper_probe,
        taper_study,
    )

    inquiry = investigation.verify(package, checks, visual)
    from . import review_evidence

    challenge = review_evidence.run(package, checks, visual, inquiry, verify=True)
    benchmark = bore_benchmark.verify(package, visual["status"] == "reviewed")
    misses = port_witness.false_clears(package, benchmark, verify=True)
    search = port_search.verify(package, visual["status"] == "reviewed")
    transfer = port_transfer.run(package, benchmark, search, verify=True)
    plates = plate_pilot.run(package, visual, verify=True)
    depth = plate_depth.run(package, plates, verify=True)
    require(
        all(visual[k] == search[k] for k in ("model", "revision", "worker")),
        "port reviewer mismatch",
    )
    index = read(package, "metadata.json")
    require(
        checks == read(package, "engineering.json")
        and visual == read(package, "visual.json"),
        "review evidence changed",
    )
    variants = index["verification"]
    require(
        len(variants) == len({r["sha256"] for r in variants}) == 12,
        "incomplete corner set",
    )
    for row in variants:
        name, kind = row["case"], row["size_corner"]
        evidence = checks["cases"][name]["corners"][kind]["evidence"]
        meta = read(package, row["cad"] + ".json")
        bound = meta.get("assembly_sha256") or meta["installation"]["sha256"]
        require(
            bound
            == digest(package, row["cad"])
            == row["sha256"]
            == evidence["request"]["sha256"],
            "unbound corner",
        )
    roles = {
        k: {}
        for k in (
            "geometry",
            "assembly",
            "mechanical",
            "manufacturing",
            "visual",
            "metadata",
        )
    }
    findings = []
    if visual["status"] == "reviewed":
        roles["visual"] = trace(package, visual)
    else:
        roles["visual"] = {"status": "unavailable", "reason": visual["reason"]}
    for family, label in av.FAMILIES.items():
        folder = package / label
        source = index["designs"][label]["sha256"]
        cases = checks["cases"][family + "-nominal"]
        nominal = cases["corners"]["nominal"]
        process = nominal["process"]
        dims = read(folder, "assembly.step.json")["dimensions"]
        roles["metadata"][label] = inventory(folder, source)
        roles["geometry"][label] = [
            {
                "case": v["case"],
                "corner": v["size_corner"],
                "step_sha256": v["sha256"],
                "straight_mm": checks["cases"][v["case"]]["corners"][v["size_corner"]][
                    "evidence"
                ]["straight_mm"],
            }
            for v in variants
            if v["case"].startswith(family + "-")
        ]
        concept = check_candidate(folder / "Concept", source, dims, nominal)
        roles["assembly"][label] = {
            "counterexamples": counterexamples.verify(folder, nominal, dims["shaft"]),
            "formed_overlap_mm3": process["measurements"]["formed_mm3"],
            "clearances_mm": process["clearances_mm"],
            "concept": concept,
        }
        volume = checks["local_3d"][family]
        taper = taper_study.verify(
            folder,
            taper_study.plan(
                dims,
                nominal,
                visual["cases"][family]["members"],
                roles["assembly"][label]["counterexamples"],
            ),
        )
        roles["assembly"][label]["taper_study"] = taper
        probe = taper_probe.run(folder, verify=True)
        roles["assembly"][label]["taper_probe_id"] = key(probe)
        require(volume["source_sha256"] == source, "unbound 3D sensitivity")
        model = checks["models"][cases["model"]]["control"]
        response = read(folder, "assembly-contact.json")
        require(
            response["step_sha256"] == source
            and response["instances"] == roles["metadata"][label]["placements"]
            and key(response) == checks["assembly_contact_ids"][family]
            and len(response["cases"]) == 6,
            "unbound assembly contact",
        )
        roles["mechanical"][label] = {
            "assembly_reversal_deg": {
                k: v["reversal_deg"] for k, v in response["cases"].items()
            },
            "local_3d_max_share": max(
                v["max_share"] for v in volume["meshes"][-1]["cases"].values()
            ),
            "travel_refined": volume["travel_refined"],
            "flange_failures": model["flange_failures"],
            "pin_free_arc_lower_deg": process["fixed_pin_free_arc_deg"],
        }
        roles["manufacturing"][label] = {
            **process["mill"],
            "simulation": shop_review.verify(folder, nominal),
        }

        def flag(
            role,
            part,
            expected,
            observed,
            action,
            evidence,
            *,
            label=label,
            source=source,
        ):
            findings.append(
                {
                    "assembly": label,
                    "step_sha256": source,
                    "reviewer": role,
                    "component": part,
                    "severity": "HOLD",
                    "expected": expected,
                    "observed": observed,
                    "action": action,
                    "evidence": evidence,
                }
            )

        flag(
            "assembly",
            "keeper",
            "clear service path",
            process["formed_straight_insertion"],
            "Verify clip retention under load and installation/removal in a safe unloaded state.",
            label + "/Concept/candidate.step.json",
        )
        flag(
            "mechanical",
            "shaft/pin",
            "whole drive <= 0.5 deg",
            f"at least {process['fixed_pin_free_arc_deg']} deg before flange play",
            "Redesign the positive drive; do not waive loose-fit or retention limits.",
            "engineering.json",
        )
        flag(
            "assembly",
            "taper study",
            "running fit and independent retention",
            "; ".join(taper["blocked"]),
            "Do not substitute this three-body experiment into an assembly.",
            label + "/Concept/taper.step.json",
        )
        if taper["boolean_disagreements"]:
            flag(
                "geometry",
                "taper study",
                "consistent rotation witnesses",
                str(taper["boolean_disagreements"]),
                "Resolve conflicting Boolean and point evidence before crediting overlap volumes.",
                label + "/Concept/taper.step.json",
            )
        flagged = [row["angle_deg"] for row in probe["poses"] if row["boolean_flag"]]
        if flagged:
            flag(
                "geometry",
                "taper shaft",
                "consistent solid and analytic rotation checks",
                f"Unreliable overlap measurements at {flagged} degrees",
                "Do not credit these intersection volumes. Seek independent geometry review.",
                label + "/Concept/probe.json",
                source=probe["step_sha256"],
            )
        if any(r["exceeds_limit"] for r in response["cases"].values()):
            flag(
                "mechanical",
                "whole assembly",
                "loaded reversal <= 0.5 deg",
                "reduced contact sensitivity exceeds limit",
                "Validate the input joint, contact samples and preload experimentally.",
                label + "/assembly-contact.json",
            )
        if model["flange_failures"]:
            flag(
                "mechanical",
                "hub/plate",
                "original tolerance screen",
                ", ".join(model["flange_failures"]),
                "Retain the one-lug load case and validate contact.",
                "engineering.json",
            )
        core = process["mill"]["outer_orbit_floor_core_diameter_mm"]
        if core > 0:
            flag(
                "manufacturing",
                "plate",
                "no floor core",
                f"{core:.3f} mm diameter",
                "Add a center pass; validate toolpath and holder.",
                "engineering.json",
            )
        for which in specialists.CONTROLS:
            trial = visual.get("trials", {}).get(which)
            if not trial or not trial["results"][family]["discriminated"]:
                flag(
                    "visual",
                    which,
                    "distinguish original and changed section",
                    trial["results"][family]["observed"] if trial else "unavailable",
                    "Use geometry evidence and independent review, not this classifier.",
                    "visual.json",
                )
    if "ministral" in benchmark["models"]:
        tally = benchmark["models"]["ministral"]["score"]
        if tally["false_clears"]:
            findings.append(
                {
                    "assembly": "Benchmark",
                    "step_sha256": "",
                    "reviewer": "visual",
                    "component": "held-out bore fixtures",
                    "severity": "HOLD",
                    "expected": "zero false clears",
                    "observed": str(tally["false_clears"]) + " false clears",
                    "action": "Require independent physical gauges; no model-only clearance.",
                    "evidence": "Benchmark/misses.json",
                }
            )
    for i, row in enumerate(search["rows"]):
        digest_id = row["sha256"]
        sample = search["witnesses"][digest_id]
        expected = sample["gauge"]
        vote = search["votes"].get(digest_id)
        for reviewer, observed in [
            ("visual", vote["decision"] if vote else "unavailable"),
            (
                "visual detail",
                search["detail"]["decisions"][digest_id] if vote else "unavailable",
            ),
            ("geometry", sample["confirmed_search"]),
            *(
                (name, head["predictions"][digest_id]["sweep"])
                for name, head in transfer["heads"].items()
            ),
        ]:
            if observed != expected:
                findings.append(
                    {
                        "assembly": "PortSearch",
                        "step_sha256": digest_id,
                        "reviewer": reviewer,
                        "component": f"three-port coupon {i:02}",
                        "severity": "HOLD",
                        "expected": expected,
                        "observed": observed,
                        "action": "Inspect all planes and verify each port with a solid gauge. No visual clearance credit.",
                        "evidence": "PortSearch/transfer.json"
                        if reviewer in transfer["heads"]
                        else "PortSearch/search.json",
                    }
                )
    from . import qualification

    report = {
        "schema": "hexera/panel/1",
        "external_evidence_id": qualification.export(package, index, findings),
        "challenges_id": key(challenge),
        "release": "HOLD",
        "manufacturing_qualified": False,
        "roles": roles,
        "investigation_id": key(inquiry),
        "holdout_id": key(benchmark),
        "port_search_id": key(search),
        "port_transfer_id": key(transfer),
        "plate_pilot_id": key(plates),
        "plate_depth_id": key(depth),
        "false_clear_id": key(misses),
        "findings": findings,
        "description": "Six evidence checks. Three visual sessions share one model. No independent approval.",
    }
    production_metadata.write(package / "reviews.json", report)
    with (package / "findings.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(findings[0]))
        writer.writeheader()
        writer.writerows(findings)
    links = re.findall(r'(?:href|src)="([^"]+)"', (package / "index.html").read_text())
    require(
        all(
            (package / path).is_file()
            and (package / path).resolve().is_relative_to(package.resolve())
            for path in links
        ),
        "broken review link",
    )
    return report
