"""Target reference-relative changes and display added and missing section material."""

import json
import math
import subprocess
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from ..isolation import ENV, kernel
from . import slices, viewport


def sections(step, digest, queries, rotation=None):
    if (
        not 1 <= len(queries) <= 3
        or not step.is_file()
        or not 0 < step.stat().st_size <= 32 * 1024**2
    ):
        raise ValueError("invalid section request")
    raw = step.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("changed STEP")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "input.step").write_bytes(raw)
        subprocess.run(
            kernel(
                root,
                "cad.section_worker",
                json.dumps(queries, allow_nan=False),
                json.dumps(rotation, allow_nan=False),
            ),
            env=ENV,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=40,
            check=True,
        )
        out = root / "sections.raw"
        if (
            out.is_symlink()
            or not out.is_file()
            or out.stat().st_size != len(queries) * 3 * slices.SIDE**2
        ):
            raise ValueError("missing section data")
        data = np.frombuffer(out.read_bytes(), dtype=np.uint8)
        if data.max() > 1:
            raise ValueError("invalid mask")
        return data.reshape(-1, 3, slices.SIDE, slices.SIDE).astype(bool)


def targets(first, second):
    candidates = []
    for src, other in [(second, first), (first, second)]:
        for f in src["extended"]["review"]:
            if not any(
                f["kind"] == g["kind"]
                and math.dist(f["point_mm"], g["point_mm"]) < 1e-5
                for g in other["extended"]["review"]
            ):
                candidates.append((f["point_mm"], f.get("relative_size")))
    lo, hi = np.array(first["bounds_mm"]).reshape(2, 3)
    span = float(np.linalg.norm(hi - lo))
    selected = []
    for point, scale in candidates + [
        ((lo + (hi - lo) * k).tolist(), None) for k in (0.5, 0.33, 0.67)
    ]:
        # Aim for at least 12 pixels per characteristic feature length,
        # without exceeding the original overview or collapsing the crop.
        width = (
            span * 0.06
            if scale is None
            else max(0.01, span * min(0.06, max(0.0005, 16 * scale)))
        )
        if all(
            math.dist(point, q["focus_mm"]) > min(width, q["width_mm"]) / 60
            for q in selected
        ):
            selected.append({"focus_mm": point, "width_mm": width})
        if len(selected) == 3:
            break
    return selected


def compare(before, after):
    a, b = [viewport.inspect(step, extended=True)[0] for step in (before, after)]
    queries = targets(a, b)
    return _render(before, after, [a["step_sha256"], b["step_sha256"]], queries)


def overlay(first, second, queries, *, offsets=None, rotations=None):
    """Display two co-registered solids, highlighting shared pixels, not certifying fit."""
    with TemporaryDirectory() as tmp:
        a, b = Path(tmp) / "a.step", Path(tmp) / "b.step"
        a.write_bytes(first)
        b.write_bytes(second)
        hashes = [sha256(raw).hexdigest() for raw in (first, second)]
        return _render(
            a, b, hashes, queries, assembly=True, offsets=offsets, rotations=rotations
        )


def _render(
    before, after, hashes, queries, *, assembly=False, offsets=None, rotations=None
):
    offset = 0

    def local(index):
        if offsets is None:
            return queries
        # A translated solid can be sectioned by shifting the world query
        # into its own frame. Both rasters still share the same pixel grid.
        return [
            {
                **q,
                "focus_mm": [
                    x - d for x, d in zip(q["focus_mm"], offsets[index], strict=True)
                ],
            }
            for q in queries
        ]

    def sample():
        if rotations is not None:
            return sections(before, hashes[0], queries, rotations[0]), sections(
                after, hashes[1], queries, rotations[1]
            )
        return sections(before, hashes[0], local(0)), sections(
            after, hashes[1], local(1)
        )

    try:
        first, second = sample()
    except subprocess.CalledProcessError as exc:
        if exc.returncode != 2:
            raise
        # Move both planes and their raster grids together, once only.
        # A failed contour is never silently interpreted as void.
        offset = 0.25
        queries = [
            {
                **q,
                "focus_mm": [
                    v + offset * q["width_mm"] / slices.SIDE for v in q["focus_mm"]
                ],
            }
            for q in queries
        ]
        first, second = sample()
    if assembly:
        # Navy = first, cyan = second, red = both.
        labels = np.where(first, np.where(second, 2, 1), np.where(second, 3, 0))
    else:
        labels = np.where(first, np.where(second, 1, 3), np.where(second, 2, 0))
    pixels = slices.PALETTE[labels]
    sheet = (
        np.vstack(
            [
                np.hstack(
                    [
                        np.pad(panel, ((1, 1), (1, 1), (0, 0)), constant_values=165)
                        for panel in row
                    ]
                )
                for row in pixels
            ]
        )
        .repeat(2, axis=0)
        .repeat(2, axis=1)
    )
    image = slices.png(sheet)
    report = {
        "queries": queries,
        "retry_offset_pixels": offset,
        "step_sha256": hashes,
        "png_sha256": sha256(image).hexdigest(),
    }
    if assembly:
        if rotations is not None:
            report["rotations"] = rotations
        if offsets is not None:
            report["offsets_mm"] = offsets
        return {**report, "shared_pixels": int((first & second).sum())}, image
    return {
        **report,
        "added_pixels": int((second & ~first).sum()),
        "removed_pixels": int((first & ~second).sum()),
        "status": "difference_observed" if (first != second).any() else "inconclusive",
    }, image
