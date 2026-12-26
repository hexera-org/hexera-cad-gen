"""Blind controls and role-specific, evidence-directed camera sessions."""

import math

import numpy as np

from data_gen.cad import attachment, critic

from . import assembly_vision as av
from .strength_study import read
from .vehicle_checks import require

CONTROLS = {
    "shaft": "pin omitted",
    "keeper": "straight blank instead of formed keeper",
    "lug": "plate raised 0.40 mm to close floor gap",
}
ROLES = {
    "assembly": (
        "keeper",
        "pin",
        "Inspect keeper installation.",
        "Is a transverse keeper hole visible near the pin end?",
    ),
    "geometry": (
        "shaft",
        "shaft",
        "Inspect cross-bore alignment.",
        "Is a cross-bore visible in the shaft?",
    ),
    "manufacturing": (
        "lug",
        "plate",
        "Inspect the two blind lug pockets.",
        "Can you see two larger recesses among the mounting holes?",
    ),
}


def compare(original, control):
    observed = original["choice"] + control["choice"]
    return {"expected": "AB", "observed": observed, "discriminated": observed == "AB"}


def batch(files, items):
    images = []
    hashes = []
    questions = []
    for ctx, view, question in items:
        raw = critic._artifact(ctx[0], view["image"] + ".png")
        require(attachment.digest(raw) == view["sha256"], "changed trial image")
        hashes.append(view["sha256"])
        images.append(av.pixels(raw))
        questions.append(question)
    result = av.lv.infer(files, np.stack(images), questions, "ABC")
    return {**result, "images": hashes, "questions": questions}


def section(row, which):
    (view,) = [v for v in row["views"] if v["image"] == which]
    return view


def challenge(files, contexts, rows, which):
    items = []
    altered = []
    for ctx, row in zip(contexts, rows, strict=True):
        orig = section(row, which)
        control = av.cut(ctx, which, control=True)
        require(orig["sha256"] != control["sha256"], "identical defect control")
        altered.append(control)
        items.extend((ctx, view, av.QUESTIONS[which]) for view in (orig, control))
    result = batch(files, items)
    results = {
        family: compare(*result["predictions"][2 * i : 2 * i + 2])
        for i, family in enumerate(av.FAMILIES)
    }
    return {
        "change": CONTROLS[which],
        "controls": altered,
        "batch": result,
        "results": results,
    }


def aim(which, dims, choice):
    z = dims["height"] - dims["end"]
    x = dims["hub"] / 2 + dims["wire"] / 2 + av.dr.KEEPER_GAP
    r = dims["pcd"] / 2 - dims["lug_inset"]
    focus, width, eyes = {
        "keeper": (
            [x, 0, z],
            dims["pin"] + 4,
            [[0, -1, 0], [0.25, 1, 0.25], [0, -1, 0.6]],
        ),
        "shaft": (
            [0, 0, z],
            dims["shaft"] * 1.5,
            [[1, 0, 0], [-1, 0.3, 0.2], [1, 0.2, -0.3]],
        ),
        "lug": (
            [0, 0, 0],
            2 * (r + dims["lug_radius"] + 3),
            [[0, 0, 1], [0.1, -0.5, 1], [0, 0.5, 1]],
        ),
    }[which]
    return focus, width, eyes["ABC".index(choice)]


def inspect_part(ctx, role, choice):
    folder, _, dims, members = ctx
    which, part, *_ = ROLES[role]
    digest = members[part]["sha256"]
    focus, width, eye = aim(which, dims, choice)
    scan, _ = av.viewport.inspect(folder / (part + ".step"), expected=digest)
    lo, hi = np.array(scan["bounds_mm"]).reshape(2, 3)
    zoom = min(32.0, max(0.25, float(1.05 * np.linalg.norm(hi - lo) / width)))
    options = {
        "direction": eye,
        "focus_mm": focus,
        "zoom": zoom,
        "detail": True,
        "mode": "depth" if choice == "C" else "studio",
        "cad_normals": True,
    }
    return av.camera(folder, role + "-isolated", part, digest, options)


def revisit(ctx, role, first, answer):
    folder = ctx[0]
    report = read(folder, first["image"] + ".json")
    require(
        report["png_sha256"] == first["sha256"]
        and report["step_sha256"] == first["step_sha256"],
        "stale coverage",
    )
    unseen = report["coverage"]["followups"]
    focus = first["camera"]["focus_mm"]
    width = report["width_mm"]
    # An unresolved end cap is not evidence about a cross-hole at the other end.
    # Require the feature center to stay in the central half of the new field.
    local = [
        r
        for r in unseen
        if math.dist(r["camera"]["focus_mm"], focus)
        <= 0.25 * width * min(1, first["camera"]["zoom"] / r["camera"]["zoom"])
    ]
    if role == "manufacturing" and answer != "A":
        return "verify opposite pocket in material section", av.cut(
            ctx, "lug", opposite=True
        )
    if answer == "A" and local:
        options = local[0]["camera"]
        reason = f"inspect unresolved face {local[0]['face']}"
    elif answer == "A":
        direction = {
            "geometry": [1, 0, 0],
            "assembly": [0, -1, 0],
            "manufacturing": [0, 0, 1],
        }[role]
        options = {
            **first["camera"],
            "direction": direction,
            "mode": "depth",
            "edges": False,
        }
        if role != "manufacturing":
            options["zoom"] = min(32, first["camera"]["zoom"] * 1.4)
        reason = "axial depth check at the same feature; no suitable local face"
    else:
        options = {
            **first["camera"],
            "direction": [-x for x in first["camera"]["direction"]],
            "mode": "depth",
            "cutaway": True,
        }
        reason = "reverse depth cut at the feature plane"
    try:
        view = av.camera(
            folder, role + "-retry", first["part"], first["step_sha256"], options
        )
    except ValueError:
        reason += "; sample unavailable, retry feature normals"
        view = av.camera(
            folder,
            role + "-retry",
            first["part"],
            first["step_sha256"],
            {**first["camera"], "mode": "normals"},
        )
    return reason, view


def directed(files, contexts, rows, role):
    which, part, brief, question = ROLES[role]
    initial = [section(r, which) for r in rows]
    prompt = (
        brief
        + f" Choose an isolated {part} camera. A: axial. B: oblique. C: angled depth."
    )
    nav = batch(
        files,
        [(ctx, view, prompt) for ctx, view in zip(contexts, initial, strict=True)],
    )
    first = [
        inspect_part(ctx, role, p["choice"])
        for ctx, p in zip(contexts, nav["predictions"], strict=True)
    ]
    prompt = question + " A: yes. B: no. C: unclear."
    verdict = batch(
        files, [(ctx, view, prompt) for ctx, view in zip(contexts, first, strict=True)]
    )
    extra = [
        revisit(ctx, role, v, p["choice"])
        for ctx, v, p in zip(contexts, first, verdict["predictions"], strict=True)
    ]
    follow = batch(
        files,
        [
            (ctx, v, av.QUESTIONS["lug"] if v["tool"] == "section" else prompt)
            for ctx, (reason, v) in zip(contexts, extra, strict=True)
        ],
    )
    return {
        "interface": which,
        "navigation": nav,
        "observation": verdict,
        "followup": follow,
        "sessions": {
            f: {
                "views": [v, w],
                "reason": reason,
                "stop": "two-view budget exhausted",
                "authority": "advisory",
            }
            for f, v, (reason, w) in zip(av.FAMILIES, first, extra, strict=True)
        },
    }


def run(files, contexts, audit, progress=None):
    rows = list(audit["cases"].values())
    audit.update(
        authority="advisory only",
        family_order=list(av.FAMILIES),
        trials={},
        specialists={},
    )
    for which in CONTROLS:
        if progress:
            progress("blind control: " + which)
        audit["trials"][which] = challenge(files, contexts, rows, which)
    audit["paired_controls_passed"] = sum(
        r["discriminated"]
        for trial in audit["trials"].values()
        for r in trial["results"].values()
    )
    from . import perception

    perception.run(files, contexts, audit, progress)
    for role in ROLES:
        if progress:
            progress("visual specialist: " + role)
        audit["specialists"][role] = directed(files, contexts, rows, role)
