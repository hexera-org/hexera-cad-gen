"""Bounded offline visual tool loop over finished, identified STEP members."""

import os
import subprocess
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import (
    assembly_scene_worker,
    attachment,
    critic,
    slices,
    thread,
    viewport,
)
from data_gen.strict import key

from . import design_revision as dr
from . import local_vision as lv
from .strength_study import read
from .vehicle_checks import require

FAMILIES = {"00": "Compact", "03": "High-load"}
TOOLS = {"A": "keeper", "B": "shaft", "C": "lug"}
QUESTIONS = {
    "keeper": "Gold wire, orange pin. Can the rigid wire slide horizontally through the pin as shown? A: bent ends obstruct insertion. B: straight path open. C: unclear.",
    "shaft": "Orange cross-pin, grey shaft, blue hub. Does the pin pass through the shaft? A: yes. B: missing or displaced. C: unclear.",
    "lug": "Blue hub, green plate. Is there a white gap under the lug tip? A: visible gap. B: bottomed out. C: unclear.",
}
ANSWERS = {
    "keeper": ("suspected insertion obstruction", "appears open"),
    "shaft": ("pin visible through shaft", "suspected missing or displaced pin"),
    "lug": ("tip gap visible", "suspected bottom contact"),
}
NAVIGATE = "Inspect this CAD assembly. Which hidden interface most needs a section next? A: keeper wire and pin end. B: shaft cross-bore. C: torque lug and blind pocket."
DETAIL = {
    "keeper": "Can you see two bent legs on a U-shaped wire?",
    "shaft": "Is a transverse hole visible in the shaft?",
    "pin": "Can you see a transverse keeper hole near the small end of the pin?",
    "hub": "Are two bosses visible on the flange face?",
    "plate": "Are two larger circular recesses visible among the mounting holes?",
    "assembly": "Can you see a wire keeper at the pin end?",
}


def pixels(raw):
    """Only consume the internal unfiltered, single-IDAT RGB format."""
    n = int.from_bytes(raw[16:20], "big")
    require(
        n in (192, 280, 321, 384, 560, 641) and n == int.from_bytes(raw[20:24], "big"),
        "invalid visual panel",
    )
    rows = np.frombuffer(zlib.decompress(raw[41:-16]), np.uint8).reshape(n, 1 + n * 3)
    require(not rows[:, 0].any(), "unsupported PNG filter")
    if n == 560:
        return (
            rows[:, 1:]
            .reshape(280, 2, 280, 2, 3)
            .mean(axis=(1, 3))
            .round()
            .astype(np.uint8)
        )
    ix = ((np.arange(280) + 0.5) * n / 280).astype(int)
    return rows[:, 1:].reshape(n, n, 3)[ix[:, None], ix]


def scene(folder, request):
    return thread._worker(folder, "cad.assembly_scene_worker", request, "scene.json")


def prepare(study, package, family):
    name = family + "-nominal"
    src = study / "threaded/nominal" / (name + "-installed")
    record = read(study)["cases"][name]["corners"]["nominal"]
    inst = read(src, "installation.json")
    raw = critic._artifact(src, "assembly.step", 32 * 1024**2)
    require(
        key(inst) == record["installation_id"]
        and attachment.digest(raw) == inst["sha256"] == record["assembly_sha256"],
        "changed visual source",
    )
    folder = package / FAMILIES[family]
    folder.mkdir(mode=0o700)
    path = folder / "assembly.step"
    path.write_bytes(raw)
    req = {"signatures": inst["signatures"], "sha256": inst["sha256"]}
    dims = read(study / name, "recipe.json")["dimensions"]
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "assembly.step").write_bytes(raw)
        members = scene(work, req)["members"]
        require(
            set(members) == set(assembly_scene_worker.PARTS), "missing visual member"
        )
        for k, member in members.items():
            part = critic._artifact(work, k + ".step", 32 * 1024**2)
            require(attachment.digest(part) == member["sha256"], "changed part")
            (folder / (k + ".step")).write_bytes(part)
    return folder, req, dims, members


def camera(folder, stem, part, digest, options):
    report, image = viewport.inspect(
        folder / (part + ".step"), options, expected=digest
    )
    require(
        report["png_sha256"] == attachment.digest(image)
        and report["views"]["custom"]["visible_pixels"] > 0
        and not report["detail_limited"],
        "unavailable visual sample",
    )
    (folder / (stem + ".png")).write_bytes(image)
    (folder / (stem + ".json")).write_bytes(attachment.encode(report))
    return {
        "tool": "camera",
        "part": part,
        "image": stem,
        "camera": options,
        "coverage": report["status"],
        "sha256": report["png_sha256"],
        "step_sha256": digest,
    }


def cut(
    context, which, *, control=False, opposite=False, local=False, inspection=False
):
    folder, req, d, _ = context
    z = d["height"] - d["end"]
    x = d["hub"] / 2 + d["wire"] / 2 + dr.KEEPER_GAP
    arm = d["pcd"] / 2 - d["lug_inset"]
    specs = {
        "keeper": ("x", [x, 0, z + 2], 17, ["pin", "keeper"]),
        "shaft": ("z", [0, 0, z], 42, ["hub", "shaft", "pin", "keeper"]),
        "lug": ("y", [arm, 0, -1.6], 11, ["hub", "plate"]),
    }
    axis, focus, width, keys = specs[which]
    if opposite:
        require(which == "lug" and not control, "expected opposing lug")
        focus[0] = -arm
    stem = "control-" + which if control else "opposing-lug" if opposite else which
    if local:
        require(which == "lug" and not (opposite or control), "invalid section detail")
        focus[2] = -d["lug_height"] - d["lug_bottom"] / 2
        width = 4 * d["lug_bottom"]
        stem = "floor-detail"
    if inspection:
        stem = "investigate-" + stem
    spec = {"axis": axis, "focus": focus, "width": width, "keys": keys}
    request = {**req, "section": spec}
    if control:
        request["challenge"] = which
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "assembly.step").write_bytes(
            critic._artifact(folder, "assembly.step", 32 * 1024**2)
        )
        data = scene(work, request)
        if control and which == "lug":
            overlay = slices.png(
                np.fromfile(work / "overlap.rgb", dtype=np.uint8).reshape(
                    slices.SIDE, slices.SIDE, 3
                )
            )
            (folder / "control-overlap.png").write_bytes(overlay)
            data["overlay_sha256"] = attachment.digest(overlay)
        raw = critic._artifact(work, "section.rgb", slices.SIDE**2 * 3)
    rgb = np.frombuffer(raw, np.uint8).reshape(slices.SIDE, slices.SIDE, 3)
    require(
        all(
            np.any(np.all(rgb == assembly_scene_worker.COLORS[k], axis=2))
            for k in keys
            if not (control and which == "shaft" and k == "pin")
        ),
        "missing section color",
    )
    image = slices.png(rgb)
    (folder / (stem + ".png")).write_bytes(image)
    return {
        "tool": "section",
        "image": stem,
        "control": control,
        "step_sha256": req["sha256"],
        "sha256": attachment.digest(image),
        "spec": spec,
        **data,
    }


def decide(files, contexts, views, questions):
    images = []
    for ctx, view in zip(contexts, views, strict=True):
        raw = critic._artifact(ctx[0], view["image"] + ".png")
        require(attachment.digest(raw) == view["sha256"], "stale visual input")
        images.append(pixels(raw))
    batch = lv.infer(files, np.stack(images), questions, "ABC")
    return {"questions": questions, "images": [v["sha256"] for v in views], **batch}


def snapshot():
    default = (
        Path.home()
        / ".cache/huggingface/hub"
        / ("models--" + lv.MODEL.replace("/", "--"))
        / "snapshots"
        / lv.REVISION
    )
    return Path(os.environ.get("HEXERA_VISION_SNAPSHOT", default))


def run(study, package, *, extended=False, progress=None):
    audit = {
        "model": lv.MODEL,
        "revision": lv.REVISION,
        "worker": attachment.digest(lv.WORKER.read_bytes()),
        "status": "unavailable",
        "release": "HOLD",
        "cases": {},
        "turns": [],
    }
    with ThreadPoolExecutor(max_workers=2) as pool:
        contexts = list(pool.map(lambda k: prepare(study, package, k), FAMILIES))
        for family, (_, req, _, members) in zip(FAMILIES, contexts, strict=True):
            audit["cases"][family] = {
                "sha256": req["sha256"],
                "members": members,
                "views": [],
            }
        phase = "overview"
        try:

            def overview(ctx):
                return camera(
                    ctx[0],
                    "overview",
                    "assembly",
                    ctx[1]["sha256"],
                    {"direction": [0.8, -1.5, 0.58], "mode": "faces", "zoom": 1.25},
                )

            views = list(pool.map(overview, contexts))
            for row, view in zip(audit["cases"].values(), views, strict=True):
                row["views"].append(view)
            phase = "local checkpoint"
            files = lv.weights(snapshot())
            phase = "visual controls"
            audit["controls"] = lv.infer(files, *lv._colors())
            require(
                [p["choice"] for p in audit["controls"]["predictions"]] == ["A", "B"],
                "failed visual controls",
            )
            phase = "camera selection"
            turn = decide(files, contexts, views, [NAVIGATE] * len(contexts))
            audit["turns"].append(turn)
            choices = [TOOLS[p["choice"]] for p in turn["predictions"]]
            print(
                "[production] local reviewer selected: " + ", ".join(choices),
                file=sys.stderr,
                flush=True,
            )
            phase = "selected sections"
            views = list(pool.map(cut, contexts, choices))
            for row, view in zip(audit["cases"].values(), views, strict=True):
                row["views"].append(view)
            phase = "section interpretation"
            turn = decide(files, contexts, views, [QUESTIONS[k] for k in choices])
            audit["turns"].append(turn)
            for row, which, prediction in zip(
                audit["cases"].values(), choices, turn["predictions"], strict=True
            ):
                row["finding"] = (*ANSWERS[which], "unclear")[
                    "ABC".index(prediction["choice"])
                ]
            phase = "follow-up camera"
            # Let the next action depend on the selected section, not a fixed
            # list of screenshots. The remaining interfaces are still mandatory.
            questions = []
            for which in choices:
                first = followup(which, "A")[0]
                second = followup(which, "B")[0]
                questions.append(
                    "This CAD section shows the "
                    + which
                    + f" interface. Choose the most useful follow-up view. A: isolate {first}. B: isolate {second}. C: rotate the assembled joint to a side view."
                )
            turn = decide(files, contexts, views, questions)
            audit["turns"].append(turn)
            for ctx, row, which, prediction in zip(
                contexts,
                audit["cases"].values(),
                choices,
                turn["predictions"],
                strict=True,
            ):
                part, options = followup(which, prediction["choice"])
                digest = (
                    row["sha256"]
                    if part == "assembly"
                    else row["members"][part]["sha256"]
                )
                row["views"].append(camera(ctx[0], "detail", part, digest, options))
            phase = "follow-up interpretation"
            details = [r["views"][2] for r in audit["cases"].values()]
            turn = decide(
                files,
                contexts,
                details,
                [DETAIL[v["part"]] + " A: yes. B: no. C: unclear." for v in details],
            )
            audit["turns"].append(turn)
            for row, pred in zip(
                audit["cases"].values(), turn["predictions"], strict=True
            ):
                row["detail_question"] = DETAIL[row["views"][2]["part"]]
                row["detail_answer"] = {"A": "yes", "B": "no", "C": "unclear"}[
                    pred["choice"]
                ]
            phase = "coverage backstop"
            for ctx, row in zip(contexts, audit["cases"].values(), strict=True):
                for which in TOOLS.values():
                    if which != row["views"][1]["image"]:
                        row["views"].append(cut(ctx, which))
            for index in (3, 4):
                views = [r["views"][index] for r in audit["cases"].values()]
                turn = decide(
                    files, contexts, views, [QUESTIONS[v["image"]] for v in views]
                )
                audit["turns"].append(turn)
                for row, view, pred in zip(
                    audit["cases"].values(), views, turn["predictions"], strict=True
                ):
                    row.setdefault("additional", {})[view["image"]] = (
                        *ANSWERS[view["image"]],
                        "unclear",
                    )["ABC".index(pred["choice"])]
            if extended:
                from . import assembly_specialists

                phase = "challenge and directed inspection"
                assembly_specialists.run(files, contexts, audit, progress)
            require(
                attachment.digest(lv.WORKER.read_bytes()) == audit["worker"],
                "changed reviewer",
            )
            audit["status"] = "reviewed"
        except (
            OSError,
            RuntimeError,
            subprocess.SubprocessError,
            ValueError,
            KeyError,
            IndexError,
            zlib.error,
        ) as exc:
            audit["reason"] = f"{phase}: {type(exc).__name__}"
    return audit


def followup(which, choice):
    parts = {
        "keeper": ("keeper", "pin"),
        "shaft": ("shaft", "pin"),
        "lug": ("hub", "plate"),
    }
    if choice == "C":
        return "assembly", {"direction": [1, 0, 0], "mode": "faces", "zoom": 1.2}
    part = parts[which]["AB".index(choice)]
    eye = {
        "hub": [0.5, -1, -0.8],
        "plate": [0.5, -1, 0.8],
        "pin": [0.25, -1, 0.2],
        "keeper": [1, -0.3, 0.25],
        "shaft": [1, -0.3, 0.4],
    }[part]
    return part, {"direction": eye, "detail": True, "cad_normals": True}


def reconcile(checks, visual):
    """Keep the original prediction and require investigation of false clears."""
    issues = []
    for family, label in FAMILIES.items():
        case = visual["cases"][family]
        nominal = checks["cases"][family + "-nominal"]["corners"]["nominal"]
        require(
            case["sha256"] == nominal["evidence"]["request"]["sha256"], "stale review"
        )
        if visual["status"] != "reviewed":
            continue
        answers = {case["views"][1]["image"]: case["finding"], **case["additional"]}
        require(set(answers) == set(TOOLS.values()), "incomplete section decisions")
        if (
            answers["keeper"] == "appears open"
            and nominal["process"]["formed_straight_insertion"] == "blocked"
        ):
            issues.append(
                {
                    "assembly": label,
                    "feature": "keeper",
                    "decision": "blocked",
                    "action": "Visual false clear: STEP interference blocks straight insertion of the formed wire. Review in-place forming or replace the keeper.",
                    "step_sha256": case["sha256"],
                }
            )
        if "measurements" in nominal["process"]:
            data = nominal["process"]["measurements"]
            if (
                answers["shaft"] == ANSWERS["shaft"][1]
                and data["cross"]["diameter"] > data["stem_mm"]
                and data["cross"]["center"]
                in [
                    r["center"]
                    for r in data["pin"]
                    if r["axis"] == "x" and r["diameter"] == data["stem_mm"]
                ]
            ):
                issues.append(
                    {
                        "assembly": label,
                        "feature": "shaft",
                        "decision": "aligned",
                        "action": "Visual pin concern conflicts with the matched pin and aligned bore. Inspect seating and free rotation separately.",
                        "step_sha256": case["sha256"],
                    }
                )
            finish = nominal["evidence"]["measured"]["finish"]
            tip = min(
                r["center_mm"][2] for v in finish["hub"] for r in v["Cone"]["rims"]
            )
            floor = max(
                min(r["center_mm"][2] for r in v["Torus"]["rims"])
                for v in finish["plate"]
            )
            if answers["lug"] == ANSWERS["lug"][1] and tip - floor > 1e-5:
                issues.append(
                    {
                        "assembly": label,
                        "feature": "lug",
                        "decision": "gap measured",
                        "action": f"Visual bottom contact conflicts with {tip - floor:.4f} mm axial separation from measured finish rims.",
                        "step_sha256": case["sha256"],
                    }
                )
    return issues


def report(package, checks, visual):
    issues = reconcile(checks, visual)
    (package / "conflicts.json").write_bytes(attachment.encode(issues))
    pages = [
        """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Hexera | Assembly review</title><style>body{max-width:1000px;margin:auto;padding:3%;font:16px/1.5 system-ui;color:#15364b;background:#f3f7fa}section{padding:18px;background:white;margin:20px auto;border:1px solid #cedce4}b{color:#a63811}figure{margin:0}div{display:grid;grid-template-columns:repeat(auto-fit,minmax(155px,1fr));gap:10px}img{width:100%}figcaption,small{font-size:13px}a{color:#00655d}</style><b>HOLD · NOT FOR MANUFACTURE</b><h1>Hexera / Assembly review</h1>"""
    ]
    pages.append(
        '<p><a href="metadata.json">Metadata and CAD file index</a> · <a href="inputs.json">Design inputs</a> · <a href="engineering.json">Engineering checks</a> · <a href="visual.json">Visual review</a> · <a href="conflicts.json">Conflicts</a></p>'
    )
    pages.append(
        '<p><a href="reviews.json">Six review records</a> · <a href="findings.csv">Findings and actions</a></p>'
    )
    pages.append(
        f"<p>Run: {escape(package.parent.name)}. This is a snapshot. Check the current attempt in Hexera-Run before using these files.</p>"
    )
    pages.append(
        "<p>All STEP dimensions in mm. Open the assembly for the nominal design. Verification files are separate size and height challenges, not parts to add. JSON sidecars describe installed solids; construction histories describe earlier stock, not native parametric STEP features.</p>"
    )
    pages.append(
        f"<p>Offline visual run: {escape(visual['status'])}. {escape(visual.get('reason', ''))} Model selections are advisory. Partial camera coverage cannot certify the assembly. Only nominal assemblies receive visual review.</p>"
    )
    pages.append(
        "<p>Sections: blue hub, green plate, grey shaft, orange pin, gold wire. White denotes empty space. Do not measure clearances from these pixels.</p>"
    )
    for issue in issues:
        pages.append(f"<p><b>{issue['assembly']} / {issue['action']}</b></p>")
    pages.append(
        "<p>Depth views: dark = far, light = near. Each panel uses its own depth range. Face-ID colors on legacy views do not identify components.</p>"
    )
    if "paired_controls_passed" in visual:
        pages.append(
            f"<p><b>Visual discrimination: {visual['paired_controls_passed']}/6 paired controls.</b> One shared model, no release authority. Changes below are section tests, not design revisions.</p>"
        )
    inquiry = (
        read(package, "investigations.json")
        if (package / "investigations.json").exists()
        else None
    )
    if inquiry:
        pages.append(
            '<p>Independent review and physical qualification outstanding. <a href="qualification.json">Required evidence by STEP revision</a> · <a href="qualification.csv">Blank external worksheet</a>. No authorization to build or test.</p>'
        )
        benchmark = read(package / "Benchmark", "benchmark.json")
        from . import plate_gallery, port_search

        pages.append(
            plate_gallery.gallery(
                read(package / "PlatePilot", "pilot.json"),
                read(package / "PlatePilot", "depth.json"),
            )
        )
        pages.append(port_search.gallery(read(package / "PortSearch", "search.json")))
        transfer = read(package / "PortSearch", "transfer.json")
        pages.append(
            '<p><a href="PortSearch/transfer.json">Single-bore classifiers on three-port coupons</a> · unchanged weights, image-derived mouths, development test only.</p>'
        )
        for name, head in transfer["heads"].items():
            pages.append(
                f"<p>{escape(name)}: {head['central']['localized']}/{head['central']['defects']} located on the center plane; {head['sweep']['localized']}/{head['sweep']['defects']} using three planes. Sweep: {head['sweep']['false_clears']} false clears, {head['sweep']['false_alarms']} false alarms, {head['sweep']['abstentions']} abstentions.</p>"
            )
        selection = read(package, "challenges.json")["selection"]
        pages.append(
            f'<p><a href="challenges.json">Controller challenges and selection metrics</a> · {selection["first_model_quantitative"]}/{selection["sessions"]} sessions chose a quantitative check first. {selection["fallbacks"]} menu fallbacks. {selection["abstaining_sessions"]} uncertain sessions.</p>'
        )
        pages.append(
            '<h2>Held-out STEP bore challenge</h2><p><a href="Benchmark/benchmark.json">48 separate fixtures · four training families and four test families</a>. The adapted head is a small local classifier, not a change to the language model.</p>'
        )
        for model, entry in benchmark["models"].items():
            tally = entry["score"]
            if tally["false_clears"]:
                pages.append(
                    f"<p><b>{escape(model)} missed {tally['false_clears']} obstructed passages. Do not rely on this classifier for clearance.</b></p>"
                )
            pages.append(
                f"<p>{escape(model)}: {tally['correct']}/{tally['examples']} correct, {tally['false_clears']} false clears, {tally['false_alarms']} false alarms, {tally['abstentions']} abstentions.</p>"
            )
        locations = benchmark["location_witnesses"]
        misses = read(package / "Benchmark", "misses.json")
        if misses["misses"]:
            pages.append(
                f'<details><summary>Inspect {len(misses["misses"])} false clears · {misses["confirmed"]} STEP-confirmed points</summary><p><a href="Benchmark/misses.json">Point and cube checks</a> · XYZ in mm; volume is the full gauge interference.</p><div>'
            )
            for miss in misses["misses"]:
                stem = escape(miss["stem"])
                point = (
                    ", ".join(f"{n:.3f}" for n in miss["point_mm"])
                    if miss["confirmed"]
                    else "unverified"
                )
                pages.append(
                    f'<figure><a href="Benchmark/{stem}.png"><img src="Benchmark/{stem}.png" alt="{stem}"></a><figcaption><a href="Benchmark/{stem}.step">{stem}</a> · {miss["volume_mm3"]:.3f} mm³ · point: {point}</figcaption></figure>'
                )
            pages.append("</div></details>")
        pages.append(
            f"<p>Deterministic known-axis localization: {locations['located']}/{locations['defects']} obstruction witnesses inside the injected defect. Not model credit.</p>"
        )
        pages.append(
            '<p><a href="investigations.json">Reviewer context, measurements and motion history</a> · Red marks overlapping section masks, not a measured interference volume.</p>'
        )
    if "perception" in visual:
        scores = visual["perception"]
        pages.append(
            f"<p>Focused visual questions: {scores['passed_pairs']}/6 pairs correct in both orders ({scores['distinct_pairs']} distinct pairs). Not an engineering pass. Reference maximum logit difference: {visual['reference_check']['max_abs_logit_error']:.5g}.</p>"
        )
    for family, label in FAMILIES.items():
        engineering_case = checks["cases"][family + "-nominal"]
        nominal = engineering_case["corners"]["nominal"]
        folder = package / label
        (folder / "Plate.svg").write_text(nominal["sheet"])
        (folder / "BOM.csv").write_text(nominal["bom"])
        case = visual["cases"][family]
        require(
            nominal["evidence"]["request"]["sha256"]
            == case["sha256"]
            == attachment.digest((folder / "assembly.step").read_bytes()),
            "visual and engineering artifacts differ",
        )
        pages.append(
            f'<section><h2>{label}</h2><p><a href="{label}/assembly.step">Assembly STEP</a> · <a href="{label}/assembly.step.json">Assembly metadata</a> · <a href="{label}/construction.json">Source recipes</a> · <a href="{label}/Plate.svg">Inspection drawing</a> · <a href="{label}/BOM.csv">BOM</a> · <a href="{label}/Placement-mm.csv">Placements</a></p><div>'
        )
        for view in case["views"]:
            stem = view["image"]
            require(
                attachment.digest((folder / (stem + ".png")).read_bytes())
                == view["sha256"],
                "stale view",
            )
            caption = stem + " / " + view.get("part", view["tool"])
            pages.append(
                f'<figure><img alt="{caption}" src="{label}/{stem}.png"><figcaption>{caption}</figcaption></figure>'
            )
        pages.append("</div>")
        if inquiry:
            response = read(folder, "assembly-contact.json")
            taper = read(folder / "Concept", "taper.step.json")["assessment"]
            probe = read(folder / "Concept", "probe.json")
            pages.append(
                f'<details><summary>Three-body taper seating study · HOLD</summary><a href="{label}/Concept/taper.step">Separate STEP</a> · <a href="{label}/Concept/taper.step.json">Reinspection</a><p>Zero clearance at seat violates running fit. No retainer. Boolean / point conflicts: {len(taper["boolean_disagreements"])}.</p><img style="max-width:280px" src="{label}/Concept/taper.png" alt="Seating study"></details>'
            )
            pages.append(
                f'<details><summary>Independent taper shaft check · {sum(r["boolean_flag"] for r in probe["poses"])} flagged volumes</summary><p><a href="{label}/Concept/probe.json">Reopened surfaces and refinement</a> · Ideal profiles only. Flagged volumes cannot establish clearance. All volumes in mm³.</p><table><tr><th>Twist</th><th>Boolean</th><th>Chord</th><th>Arc</th><th>Interior</th><th>Flag</th></tr>'
            )
            for r in probe["poses"]:
                pages.append(
                    f"<tr><td>{r['angle_deg']:+.2f}°</td><td>{r['boolean_mm3']:.5f}</td><td>{r['integral_mm3'][-1]:.5f}</td><td>{r['angular_integral_mm3'][-1]:.5f}</td><td>{'both' if r['common_interior'] else 'unverified'}</td><td>{'HOLD' if r['boolean_flag'] else '—'}</td></tr>"
                )
            pages.append("</table></details>")
            pages.append(
                "<details><summary>Physical floor sweep · three parallel planes</summary><div>"
                + "".join(
                    f'<figure><img src="{label}/sweep-{j}.png" alt="Section {j + 1}"><figcaption>{caption}</figcaption></figure>'
                    for j, caption in enumerate(("−½ radius", "Center", "+½ radius"))
                )
                + "</div></details>"
            )
            pages.append(
                f'<p><a href="{label}/counterexamples.json">First interference, rigid clip withdrawal and size-only feasibility</a>. A clear rod corridor is not proof that a clip can be removed.</p>'
            )
            reversal = response["cases"]["centered-3"]["reversal_deg"]
            pages.append(
                f'<p><a href="{label}/assembly-contact.json">Whole assembly contact · {response["instances"]} solids</a>. Reduced model, centered loaded reversal {reversal:.3f}°. Not a stress rating or a measured backlash.</p>'
            )
            pages.append(
                f'<p><a href="{label}/machining.json">Swept stock and center pass</a> · Separate study STEP: <a href="{label}/hub-pmi.step">Hub dimensions</a> · <a href="{label}/plate-pmi.step">Plate dimensions</a>. No process or PMI qualification.</p>'
            )
            pages.append(
                f'<p><a href="{label}/interfaces.json">Interface graph</a> · <a href="{label}/Concept/interfaces.json">Changed graph</a></p><div><figure><img src="{label}/components.png" alt="Component identities"><figcaption>Component colors</figcaption></figure>'
            )
            if "post_revision" in inquiry:
                i = list(FAMILIES).index(family)
                answer = inquiry["post_revision"]["batch"]["predictions"][i]["choice"]
                pages.append(
                    f'<figure><img src="{label}/Concept/independent.png" alt="Fresh concept section"><figcaption>Fresh concept section · purple clip visible? {("yes", "no", "unclear")["ABC".index(answer)]}. Not a retention test.</figcaption></figure>'
                )
                pages.append(
                    f'<figure><img src="{label}/control-overlap.png" alt="Overlap control"><figcaption>Injected overlap, test only</figcaption></figure><figure><img src="{label}/floor-detail.png" alt="Floor section"><figcaption>Actual floor, 1.6 mm field</figcaption></figure>'
                )
            pages.append("</div>")
            for role, states in inquiry["roles"].items():
                state = states[list(FAMILIES).index(family)]
                path = " → ".join(row["request"]["tool"] for row in state["history"])
                pages.append(
                    f"<p>{role.title()}: {escape(path)}. {escape(state['conclusion'])}</p>"
                )
        if "perception" in visual:
            pages.append(
                "<details><summary>Focused observation pairs · reference and changed sections</summary><div>"
            )
            for task in visual["perception"]["trials"]:
                for prefix in ("", "control-"):
                    pages.append(
                        f'<figure><img src="{label}/focus-{prefix}{task}.png" alt="{task}"><figcaption>{task} · {"control" if prefix else "original"}</figcaption></figure>'
                    )
            pages.append("</div></details>")
        for role, record in visual.get("specialists", {}).items():
            session = record["sessions"][family]
            i = visual["family_order"].index(family)
            pages.append(f"<h3>{role.title()} · {escape(session['reason'])}</h3><div>")
            for view, turn in zip(
                session["views"], ("observation", "followup"), strict=True
            ):
                batch = record[turn]
                stem = view["image"]
                require(
                    attachment.digest((folder / (stem + ".png")).read_bytes())
                    == view["sha256"]
                    == batch["images"][i],
                    "stale specialist image",
                )
                text = (
                    escape(batch["questions"][i])
                    + " Model: "
                    + batch["predictions"][i]["choice"]
                )
                pages.append(
                    f'<figure><img src="{label}/{stem}.png" alt="{role}"><figcaption>{text}</figcaption></figure>'
                )
            pages.append("</div>")
        for which, trial in visual.get("trials", {}).items():
            row = trial["results"][family]
            pages.append(
                f'<details><summary>Control: {escape(trial["change"])} · expected {row["expected"]}, observed {row["observed"]}</summary><div><figure><img src="{label}/{which}.png" alt="original"><figcaption>Original</figcaption></figure><figure><img src="{label}/control-{which}.png" alt="control"><figcaption>Test only</figcaption></figure></div></details>'
            )
        if "finding" in case:
            pages.append(
                f"<p>Model selected {case['views'][1]['image']}: {case['finding']}.</p>"
            )
        if "detail_answer" in case:
            pages.append(
                f"<p>Follow-up: {case['views'][2]['part']}. {case['detail_question']} Model: {case['detail_answer']}.</p>"
            )
        for name, answer in case.get("additional", {}).items():
            pages.append(f"<p>Additional section / {name}: {answer}.</p>")
        for k, member in case["members"].items():
            require(
                attachment.digest((folder / (k + ".step")).read_bytes())
                == member["sha256"],
                "stale member",
            )
        pages.append(
            "<p>Standalone STEP: "
            + " · ".join(
                f'<a href="{label}/{k}.step">{k}</a> (<a href="{label}/{k}.step.json">metadata</a>)'
                for k in case["members"]
            )
            + "</p>"
        )
        pages.append(
            "<details><summary>Verification assemblies</summary>"
            + "".join(
                f'<p><a href="{label}/Verification/{height}-{size}.step">{height} / {size}</a> · <a href="{label}/Verification/{height}-{size}.step.json">metadata</a></p>'
                for height in ("nominal", "short")
                for size in dr.CORNERS
                if (height, size) != ("nominal", "nominal")
            )
            + "</details>"
        )
        for name, model in checks["models"][engineering_case["model"]].items():
            worst = max(
                s["motion"][law]["reversal_deg"]
                for s in model["sections"].values()
                for law in ("uniform", "tip_biased")
            )
            size = model["target"]["loads"]["radial_error_each_mm"] * 1000
            pages.append(
                f"<p>{name} ±{size:g} µm per radius: {worst:.4f}° worst one-lug flange reversal. Flags: {', '.join(model['flange_failures']) or 'none in this screen'}.</p>"
            )
        process = nominal["process"]
        if family in checks.get("local_3d", {}):
            volume = checks["local_3d"][family]
            rows = volume["meshes"][-1]["cases"]
            peak = max(r["max_share"] for r in rows.values())
            pages.append(
                f"<p>Local 3D contact sensitivity: maximum single-lug share {peak:.1%}. Last mesh travel change {max(volume['travel_relative_change'].values()):.2%}. Fixed-axis idealization, not a stress rating.</p>"
            )
        core = process["mill"]["outer_orbit_floor_core_diameter_mm"]
        if core > 0:
            pages.append(
                f"<p><b>Manufacturing: outer orbit leaves a Ø{core:.3f} mm floor core. Center clearing required. CAM not qualified.</b></p>"
            )
        if (folder / "Concept").is_dir():
            candidate = read(folder / "Concept", "candidate.step.json")
            assessed = candidate["assessment"]
            pages.append(
                f'<h3>Unapproved alternative · HOLD</h3><p><a href="{label}/Concept/candidate.step">Concept STEP</a> · <a href="{label}/Concept/candidate.step.json">Reinspection and changed dimensions</a></p>'
            )
            pages.append(
                f'<div><figure><img src="{label}/Concept/keeper.png" alt="Concept section"><figcaption>Straight rod and clip, not the production BOM</figcaption></figure><p>Fixed-pin free arc lower bound: {assessed["before_fixed_pin_free_arc_lower_deg"]:.3f}° → {assessed["fixed_pin_free_arc_lower_deg"]:.3f}° nominal, {assessed["loose_fit_free_arc_lower_deg"]:.3f}° at loose fit. Clip spreading and removal unqualified. Flags: {escape(", ".join(assessed["geometry_failures"]))}</p></div>'
            )
        pages.append(
            f"<p><b>Design feedback:</b> fixed-pin free arc ≥{process['fixed_pin_free_arc_deg']:.2f}°. Revisit the input joint for a whole-drive 0.5° limit. Formed keeper straight insertion: {process['formed_straight_insertion']}. Check forming and removal. Validate local stress, actual hardware and process capability before release.</p></section>"
        )
    pages.append(
        '<a href="visual.json">Reviewer trace</a> · <a href="engineering.json">Engineering evidence</a></html>'
    )
    (package / "index.html").write_text("\n".join(pages))
    return issues
