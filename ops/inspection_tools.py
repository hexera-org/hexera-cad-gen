"""Allowlisted, revision-bound reviewer tools. Model output is never executable."""

from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import attachment, critic, slices, viewport
from data_gen.strict import key

from . import assembly_vision as av
from .vehicle_checks import require

INTERFACES = {
    "shaft": ("shaft", "pin"),
    "keeper": ("pin", "keeper"),
    "lug": ("hub", "plate"),
}
TOOLS = {
    "measure": set(INTERFACES),
    "motion": set(INTERFACES),
    "section": set(INTERFACES),
    "isolate": set(INTERFACES),
    "opposite": {"lug"},
    "local_gap": {"lug"},
}


def graph(signatures, dims, load, digest, concept=False):
    n = dims["holes"]
    members = {"shaft", "hub", "plate", "keeper", "pin"} | {
        f"{part}_{i}" for part in ("upper", "lower", "nut", "bolt") for i in range(n)
    }
    if concept:
        members.add("clip")
    require(set(signatures) == members, "incomplete assembly graph")
    edges = []

    def connect(a, b, role, axis, motion):
        edges.append(
            {"a": a, "b": b, "function": role, "axis": axis, "constraint": motion}
        )

    connect("shaft", "hub", "pilot", "z", "radial running fit")
    connect("shaft", "pin", "input torque", "x", "limit twist and pull")
    connect("pin", "hub", "transfer torque", "x", "limit twist and walk")
    connect("pin", "keeper", "retention", "y", "block axial escape")
    connect("keeper", "hub", "walk stop", "x", "clear when seated")
    if concept:
        connect("keeper", "clip", "rod stop", "z", "elastic installation unverified")
    connect("hub", "plate", "clamp seat", "z", "compression only")
    for sign in (-1, 1):
        connect("hub", "plate", "lug flank", "z", "unilateral torque contact")
        edges[-1].update(
            center_mm=[sign * (dims["pcd"] / 2 - dims["lug_inset"]), 0, -1.6],
            running_gap_mm=dims["lug_gap"],
        )
    for i in range(n):
        bolt, upper, lower, nut = (
            f"{k}_{i}" for k in ("bolt", "upper", "lower", "nut")
        )
        for a, b in [(bolt, upper), (upper, "hub"), ("plate", lower), (lower, nut)]:
            connect(a, b, "bearing seat", "z", "compression only")
        connect(bolt, nut, "thread", "z", "preloaded tension")
        for part in ("hub", "plate"):
            connect(bolt, part, "through hole", "z", "exclude shank contact")
    return {
        "schema": "hexera/interfaces/1",
        "step_sha256": digest,
        "units": "mm",
        "nodes": {
            k: {"center_mm": v[1:4], "volume_mm3": v[0]} for k, v in signatures.items()
        },
        "edges": edges,
        "requirements": {
            "torque_nm": load[1],
            "axial_n": load[2],
            "maximum_drive_reversal_deg": 0.5,
            "position_mm": 0.025,
            "radius_error_each_mm": 0.005,
            "minimum_web_mm": 2.5,
            "minimum_floor_mm": 2,
            "service": "verify assembly and removal; do not infer from a seated view",
        },
        "unknown": [
            "qualified material",
            "fatigue spectrum",
            "surface finish",
            "fixture",
            "actual tool and clip specifications",
        ],
        "release": "HOLD",
    }


def semantic(ctx):
    folder, req, _, _ = ctx
    options = {"direction": [0.8, -1.5, 0.58], "zoom": 1.25, "mode": "faces"}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "assembly.step").write_bytes(
            critic._artifact(folder, "assembly.step", 32 * 1024**2)
        )
        data = av.scene(work, {**req, "semantic": options})
        rgb = np.fromfile(work / "scene.rgb", dtype=np.uint8).reshape(
            viewport.SIDE, viewport.SIDE, 3
        )
    image = slices.png(rgb)
    (folder / "components.png").write_bytes(image)
    return {
        **data,
        "sha256": attachment.digest(image),
        "step_sha256": req["sha256"],
        "image": "components",
        "camera": options,
    }


def observations(nominal):
    p = nominal["process"]
    m = p["measurements"]
    e = nominal["evidence"]
    require(p["request"]["sha256"] == e["request"]["sha256"], "mixed tool sources")
    finish = e["measured"]["finish"]
    tip = min(r["center_mm"][2] for item in finish["hub"] for r in item["Cone"]["rims"])
    floor = max(
        min(r["center_mm"][2] for r in item["Torus"]["rims"])
        for item in finish["plate"]
    )
    return {
        "measure": {
            "shaft": {
                "pin_diameter_mm": m["stem_mm"],
                "cross_bore_mm": m["cross"]["diameter"],
                "radial_mm": (m["cross"]["diameter"] - m["stem_mm"]) / 2,
            },
            "keeper": {
                "hub_gap_mm": p["keeper_hub_mm"],
                "straight_blank_clearance_mm": p["clearances_mm"]["straight"],
            },
            "lug": {
                "tip_gap_mm": tip - floor,
                "straight_land_mm": e["straight_mm"],
                "seat_mm2": e["measured"]["seat_mm2"],
            },
        },
        "motion": {
            "shaft": {
                "rotation_samples": m["twist"],
                "free_arc_lower_deg": p["fixed_pin_free_arc_deg"],
            },
            "keeper": {
                "formed_translation_overlap_mm3": m["formed_mm3"],
                "in_place_forming": p["in_place_forming"],
            },
            "lug": {"displaced": e["measured"]["displaced"], "mill": p["mill"]},
        },
    }


def invoke(ctx, nominal, request):
    folder, source, _, parts = ctx
    require(
        isinstance(request, dict)
        and set(request) == {"step_sha256", "tool", "feature"}
        and request["step_sha256"]
        == source["sha256"]
        == nominal["evidence"]["request"]["sha256"],
        "unbound tool request",
    )
    tool, feature = request["tool"], request["feature"]
    require(tool in TOOLS and feature in TOOLS[tool], "unsupported inspection")
    if tool in ("measure", "motion"):
        data = observations(nominal)[tool][feature]
    elif tool == "isolate":
        part = {"shaft": "shaft", "keeper": "keeper", "lug": "hub"}[feature]
        data = av.camera(
            folder,
            "isolate-" + feature,
            part,
            parts[part]["sha256"],
            av.followup(feature, "A")[1]
            if feature != "shaft"
            else {"direction": [1, 0, 0], "mode": "studio", "detail": True},
        )
    elif tool == "local_gap":
        data = av.cut(ctx, "lug", local=True)
    else:
        data = av.cut(ctx, feature, opposite=tool == "opposite", inspection=True)
    return {
        "request": request,
        "request_id": key(request),
        "result": data,
        "evidence_id": key([request, data]),
    }
