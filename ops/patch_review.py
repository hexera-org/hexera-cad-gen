"""One-reference spatial inspection. No part names, labels or CAD in the encoder."""

import subprocess
import sys
from pathlib import Path

import numpy as np

from data_gen.cad import attachment, critic, slices
from data_gen.isolation import ENV, sandbox
from data_gen.strict import key

from . import local_vision as lv
from .vehicle_checks import require

WORKER = Path(__file__).with_name("patch_cpu.py")
GRID = 20
PATCH = 14
LEVELS = (8, 16)
FLOOR = 1e-5


def infer(files, images):
    require(
        images.shape[1:] == (280, 280, 3)
        and images.dtype == np.uint8
        and 2 <= len(images) <= 4,
        "invalid patch batch",
    )
    mounts = [
        *files,
        (lv.WORKER, "/engine/ministral_cpu.py"),
        (WORKER, "/engine/patch_cpu.py"),
    ]
    proc = subprocess.run(
        [
            *sandbox(None, files=mounts, output_limit=32768),
            "--",
            sys.executable,
            "-I",
            "-B",
            "/engine/patch_cpu.py",
        ],
        env=ENV,
        input=images.tobytes(),
        capture_output=True,
        timeout=170,
        check=True,
    )
    return proc.stdout


def unpack(raw, count):
    require(
        1 <= count <= 3 and len(raw) == count * len(LEVELS) * GRID**2 * 4,
        "wrong patch output size",
    )
    scores = np.frombuffer(raw, "<f4").reshape(count, len(LEVELS), GRID, GRID)
    require(
        np.isfinite(scores).all() and scores.min() >= 0 and scores.max() <= 2.00001,
        "invalid patch scores",
    )
    return scores


def pixel_distance(reference, candidate):
    diff = abs(reference.astype(float) - candidate).mean(axis=2) / 255
    return diff.reshape(GRID, PATCH, GRID, PATCH).mean(axis=(1, 3))


def peak(scores):
    y, x = np.unravel_index(scores.argmax(), scores.shape)
    value = float(scores[y, x])
    return {
        "distance": value,
        "center_px": None
        if value <= FLOOR
        else [int(x) * PATCH + PATCH // 2, int(y) * PATCH + PATCH // 2],
    }


def overlay(image, scores):
    # Normalize for display only. Decisions use the raw, unnormalized map.
    if scores.max() <= FLOOR:
        return slices.png(image)
    mask = np.repeat(np.repeat(scores / scores.max(), PATCH, axis=0), PATCH, axis=1)
    weight = 0.8 * np.sqrt(mask[:, :, None])
    return slices.png(
        np.rint((1 - weight) * image + weight * [255, 40, 8]).astype(np.uint8)
    )


def neighborhoods(scores, centers):
    # The spatial prior is the same for all candidates. Pool patches in a
    # fixed 1.5-patch radius around EVERY design station, not a labeled ROI.
    y, x = (np.indices(scores.shape) + 0.5) * PATCH
    support = []
    for u, v in centers:
        region = (x - u) ** 2 + (y - v) ** 2 <= (1.5 * PATCH) ** 2
        require(region.any(), "station outside field")
        support.append(float(scores[region].mean()))
    return {
        "distances": support,
        "station": None if max(support) <= FLOOR else int(np.argmax(support)),
    }


def same_outline(reference, image):
    """Plate-only translation gate. Never warp a revision to fit the reference."""

    def envelope(rgb):
        stock = rgb[:, :, 0] < 248
        # First and last occupied pixel in each row and column. Interior
        # changes remain visible; a mismatch may itself be a physical defect.
        return np.stack(
            [
                (mask.any(1), mask.argmax(1), mask[:, ::-1].argmax(1))
                for mask in (stock, stock.T)
            ]
        )

    ref = envelope(reference)
    return bool(ref[0, 0].any() and np.array_equal(ref, envelope(image)))


def compare(folder, stem, reference, candidates, files, *, verify=False, centers=None):
    images = np.stack([reference, *candidates])
    require(
        2 <= len(images) <= 4
        and images.shape[1:] == (280, 280, 3)
        and images.dtype == np.uint8,
        "invalid comparison",
    )
    result = {"input_sha256": attachment.digest(images.tobytes()), "pixel": []}
    aligned = (
        [same_outline(reference, image) for image in candidates]
        if centers
        else [True] * len(candidates)
    )

    def localize(item, distance, index):
        if not centers:
            return
        if aligned[index]:
            item["neighborhood"] = neighborhoods(distance, centers)
        else:
            item.update(
                center_px=None,
                neighborhood={"station": None, "distances": []},
                abstention="outline mismatch or empty reference",
            )

    for i, image in enumerate(candidates):
        distance = pixel_distance(reference, image)
        item = peak(distance)
        localize(item, distance, i)
        result["pixel"].append(item)
    if files is None:
        return result
    name = stem + ".f32"
    if verify:
        raw = critic._artifact(folder, name, 9600)
    else:
        raw = infer(files, images)
        (folder / name).write_bytes(raw)
    maps = unpack(raw, len(candidates))
    results = []
    for i, (image, levels) in enumerate(zip(candidates, maps, strict=True)):
        distance = levels.mean(axis=0)
        if np.array_equal(reference, image):
            require(float(levels.max()) <= FLOOR, "identical image drift")
        heat = overlay(image, distance)
        path = f"{stem}-{i}.png"
        if verify:
            require(critic._artifact(folder, path) == heat, "changed heatmap")
        else:
            (folder / path).write_bytes(heat)
        results.append(
            {**peak(distance), "overlay": path, "sha256": attachment.digest(heat)}
        )
        localize(results[-1], distance, i)
    result.update(encoder=results, maps=name, maps_sha256=attachment.digest(raw))
    return result


def identity():
    return {
        "model": lv.MODEL,
        "revision": lv.REVISION,
        "tower_worker": attachment.digest(WORKER.read_bytes()),
        "base_worker": attachment.digest(lv.WORKER.read_bytes()),
        "weights_id": key(lv.FILES),
        "levels": list(LEVELS),
        "patch_px": PATCH,
        "grid": GRID,
        "distance_floor": FLOOR,
        "scope": "Aligned visual comparison against one nominal design, not next-token classification. A low score cannot establish clearance.",
    }
