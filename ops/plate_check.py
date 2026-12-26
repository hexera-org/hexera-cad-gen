"""Read-only compare of an installed-frame revision to a pinned nominal plate."""

from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import attachment, critic, edits, fit, thread

from . import assembly_vision as av
from . import patch_review, plate_depth, plate_pilot
from .production_metadata import HOLD, write
from .vehicle_checks import require

# Only known original STEP files establish the nominal reference for this tool.
PROFILES = {
    "6f3dbcc8737d8416626d273dca319dd2d8400adb7693c569bd844dbb989151fa": [4, 18.0, 6.0],
    "9c38dd99a8e7bdb59b4c9199d3710a675020dfd0243e246d05c8fb7838a9c4d2": [6, 25.0, 7.0],
}


def evaluate(data):
    if "unverified" in data:
        require(
            data["unverified"]
            in (
                "source topology",
                "candidate topology",
                "source bounds or frame",
                "candidate bounds or frame",
            ),
            "unexpected gate",
        )
        return {
            "status": "unverified",
            "reason": data["unverified"],
            "blocked_holes": None,
            "unresolved_holes": None,
            "material_changed": None,
        }
    delta = data["delta"]
    count = len(data["stations_mm"])
    require(
        all(len(data[k]["gauges"]) == count for k in ("source", "candidate"))
        and not plate_pilot.blocked(data["source"]["gauges"]),
        "invalid reference gauges",
    )
    states = [fit.verdict(g, 0) for g in data["candidate"]["gauges"]]
    blocked = [i for i, s in enumerate(states, 1) if s == "interference"]
    unresolved = [
        i for i, s in enumerate(states, 1) if s not in ("clear", "interference")
    ]
    changed = (
        delta["symmetric_difference_mm3"] > 0 if delta["status"] == "pass" else None
    )
    reason = None
    if changed is None:
        reason = "unverified material comparison"
    elif unresolved:
        reason = "gauge contact or unresolved clearance"
    elif blocked and not changed:
        reason = "gauge and material comparison disagree"
    return {
        "status": "unverified"
        if reason
        else ("changed" if changed else "no_measured_material_change"),
        "reason": reason,
        "blocked_holes": blocked,
        "unresolved_holes": unresolved,
        "material_changed": changed,
    }


def coverage(views, changed):
    return {
        mode: {
            "localization_abstention": batch["pixel"][0].get("abstention"),
            "visual_change": bool(batch["pixel"][0]["distance"]),
            "missed_material_change": bool(
                changed and not batch["pixel"][0]["distance"]
            ),
        }
        for mode, batch in views.items()
    }


def projected_intrusions(reference, candidate, field, gauges):
    """Probe all aligned openings, not just the maximum-change patch.

    Pixels near the cylindrical boundary get a separate uncertainty band.
    These are inspection leads, never proof of material or clearance.
    """
    require(
        reference.shape == candidate.shape == (280, 280, 3)
        and 0 < field <= 200
        and 1 <= len(gauges) <= 32,
        "unsupported plate raster",
    )
    if not patch_review.same_outline(reference, candidate):
        return None
    pitch = field / 280
    half_diagonal = pitch / np.sqrt(2)
    rows, cols = np.nonzero(candidate[:, :, 0] < reference[:, :, 0])
    x = (cols - 139.5) * pitch
    y = (139.5 - rows) * pitch
    result = []
    for i, (cx, cy, radius) in enumerate(gauges, 1):
        require(
            half_diagonal < radius and max(abs(cx), abs(cy)) + radius < field / 2,
            "invalid gauge window",
        )
        depth = radius - np.hypot(x - cx, y - cy)
        core = int((depth > half_diagonal).sum())
        edge = int((np.abs(depth) <= half_diagonal).sum())
        if core or edge:
            j = int(depth.argmax())
            result.append(
                {
                    "hole": i,
                    "interior_pixels": core,
                    "boundary_pixels": edge,
                    "xy_mm": [float(x[j]), float(y[j])],
                    "center_penetration_mm": float(depth[j]),
                }
            )
    return result


def signed_coverage(data, projected):
    # Nominal/candidate use one foreground color. Lower R indicates stock.
    a, b = projected
    observed = {"added": bool((b < a).any()), "removed": bool((b > a).any())}
    result = {}
    for sign in ("added", "removed"):
        present = data["delta"][sign]["volume_mm3"] > 0
        hits = [
            row["z_mm"] for row in data["aligned_sections"] if row[sign + "_pixels"] > 0
        ]
        result[sign] = {
            "measured": present,
            "projection_signal": observed[sign],
            "section_hits_mm": hits,
            "missing_from_projection": present and not observed[sign],
            "missing_from_sections": present and not hits,
            "unexpected_section_signal": bool(hits) and not present,
        }
    return result


def run(reference, candidate, directory, *, encoder=False):
    a = edits._step(reference)
    b = edits._step(candidate)
    digest = attachment.digest(a)
    require(digest in PROFILES, "unsupported nominal plate")
    req = {
        "sha256": digest,
        "candidate_sha256": attachment.digest(b),
        "profile": PROFILES[digest],
    }
    if directory.exists() or directory.is_symlink():
        raise FileExistsError(directory)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "source.step").write_bytes(a)
        (work / "candidate.step").write_bytes(b)
        data = thread._worker(work, "cad.plate_trials_worker", req, "pilot.json")
        decision = evaluate(data)
        directory.mkdir(mode=0o700)
        summary = {
            **HOLD,
            **decision,
            "evidence": str((directory / "comparison.json").resolve()),
        }
        common = {
            "schema": "hexera/plate-check/1",
            **HOLD,
            "request": req,
            **decision,
            "measurements": data,
        }
        if "unverified" in data:
            write(
                directory / "comparison.json",
                {**common, "comparisons": {}, "encoder": None},
            )
            return summary
        for i, row in enumerate(data["aligned_sections"]):
            name = f"depth-{i:02}.png"
            raw = critic._artifact(work, name)
            require(
                row["image"] == name and attachment.digest(raw) == row["sha256"],
                "unbound aligned section",
            )
            (directory / name).write_bytes(raw)
        blocked = [
            i - 1 for i in decision["blocked_holes"] + decision["unresolved_holes"]
        ]
        detail, png = plate_depth.detail(
            work / "source.step",
            work / "candidate.step",
            [digest, req["candidate_sha256"]],
            data["delta"],
            data["stations_mm"],
            blocked,
            req["profile"][2],
        )
        if detail:
            (directory / "detail.png").write_bytes(png)
            detail["image"] = "detail.png"
        width = data["field_mm"]
        centers = [
            (140 + x * 280 / width, 140 - y * 280 / width)
            for x, y in data["stations_mm"]
        ]
        files = av.lv.weights(av.snapshot()) if encoder else None
        views = {}
        for mode in plate_pilot.MODES:
            images = []
            for name in ("source", "candidate"):
                meta = data[name]["views"][mode]
                filename = f"{name}-{mode}.png"
                raw = critic._artifact(work, filename)
                require(
                    filename == meta["image"]
                    and attachment.digest(raw) == meta["sha256"],
                    "unbound inspection panel",
                )
                (directory / filename).write_bytes(raw)
                images.append(av.pixels(raw))
            views[mode] = patch_review.compare(
                directory, mode, images[0], images[1:], files, centers=centers
            )
            if mode == "sweep":
                signs = signed_coverage(data, [img[:, :, 0] for img in images])
                leads = projected_intrusions(
                    *images, width, [[*p, 2.0] for p in data["stations_mm"]]
                )
    if decision["status"] == "no_measured_material_change" and any(
        s["unexpected_section_signal"] for s in signs.values()
    ):
        common.update(
            status="unverified", reason="section and volume evidence disagree"
        )
        summary.update(status=common["status"], reason=common["reason"])
    report = {
        **common,
        "signed_coverage": signs,
        "projected_intrusions": leads,
        "coverage": coverage(views, decision["material_changed"]),
        "comparisons": views,
        "post_measurement_sections": detail,
        "encoder": patch_review.identity() if encoder else None,
        "scope": "Aligned mm single solids. Holes numbered from 1 on inspection sheet. Gauge radius 2 mm. Not proof of fit under tolerances or motion.",
    }
    write(directory / "comparison.json", report)
    return {
        **summary,
        "blocked_without_interior_pixels": None
        if leads is None
        else sorted(
            set(decision["blocked_holes"])
            - {r["hole"] for r in leads if r["interior_pixels"]}
        ),
        "localization_withheld": [
            mode
            for mode, row in report["coverage"].items()
            if row["localization_abstention"]
        ],
        "sweep_missing_signs": [
            k for k, r in signs.items() if r["missing_from_projection"]
        ],
        "sections_missing_signs": [
            k for k, r in signs.items() if r["missing_from_sections"]
        ],
        "missed_by": [
            mode
            for mode, row in report["coverage"].items()
            if row["missed_material_change"]
        ],
        "added_mm3": data["delta"]["added"]["volume_mm3"],
        "removed_mm3": data["delta"]["removed"]["volume_mm3"],
    }
