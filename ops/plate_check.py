"""Read-only compare of an installed-frame revision to a pinned nominal plate."""

from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, critic, edits, thread

from . import assembly_vision as av
from . import patch_review, plate_depth, plate_pilot
from .production_metadata import HOLD, write
from .vehicle_checks import require

# Only known original STEP files establish the nominal reference for this tool.
PROFILES = {
    "6f3dbcc8737d8416626d273dca319dd2d8400adb7693c569bd844dbb989151fa": [4, 18.0, 6.0],
    "9c38dd99a8e7bdb59b4c9199d3710a675020dfd0243e246d05c8fb7838a9c4d2": [6, 25.0, 7.0],
}


def verdict(data):
    delta = data["delta"]
    count = len(data["stations_mm"])
    require(
        all(len(data[k]["gauges"]) == count for k in ("source", "candidate"))
        and not plate_pilot.blocked(data["source"]["gauges"]),
        "invalid reference gauges",
    )
    blocked = plate_pilot.blocked(data["candidate"]["gauges"])
    if delta["status"] != "pass":
        return "unverified", blocked
    if delta["symmetric_difference_mm3"] == 0:
        return ("unverified" if blocked else "no_measured_material_change"), blocked
    return "changed", blocked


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
    directory.mkdir(mode=0o700)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "source.step").write_bytes(a)
        (work / "candidate.step").write_bytes(b)
        data = thread._worker(work, "cad.plate_trials_worker", req, "pilot.json")
        status, blocked = verdict(data)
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
    report = {
        "schema": "hexera/plate-check/1",
        **HOLD,
        "request": req,
        "status": status,
        "blocked_holes": [i + 1 for i in blocked],
        "measurements": data,
        "comparisons": views,
        "post_measurement_sections": detail,
        "encoder": patch_review.identity() if encoder else None,
        "scope": "Aligned mm single solids. Holes numbered from 1 on inspection sheet. Gauge radius 2 mm. Not proof of fit under tolerances or motion.",
    }
    write(directory / "comparison.json", report)
    return {
        **HOLD,
        "status": status,
        "blocked_holes": report["blocked_holes"],
        "added_mm3": data["delta"]["added"]["volume_mm3"],
        "removed_mm3": data["delta"]["removed"]["volume_mm3"],
        "evidence": str((directory / "comparison.json").resolve()),
    }
