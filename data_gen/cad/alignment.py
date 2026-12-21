"""Bounded proper-rotation search on actual STEP solids, in a disposable worker."""

import json
import math
from itertools import product
from pathlib import Path

import gmsh
import numpy as np

from .difference import measure


def _read(path, scale=1.0):
    occ = gmsh.model.occ
    # Import in the new unit, not OCC dilate: converting analytic trims to
    # splines can perturb the mass properties enough to hide a small edit.
    gmsh.option.setNumber("Geometry.OCCScaling", scale)
    (part,) = occ.importShapes(str(path), format="step")
    if part[0] != 3:
        raise ValueError("single solid required")
    volume = occ.getMass(*part)
    center = np.array(occ.getCenterOfMass(*part))
    inertia = occ.getMatrixOfInertia(*part).reshape(3, 3)
    moments, axes = np.linalg.eigh(inertia)
    if not volume > 0 or not np.isfinite(center).all() or not moments[0] > 0:
        raise ValueError("invalid alignment inputs")
    return [part], volume, center, moments, axes


def _rotations(a, b):
    yield np.eye(3)
    for signs in product((-1, 1), repeat=3):
        rotation = (a * np.array(signs)) @ b.T
        if np.linalg.det(rotation) > 0 and not np.allclose(
            rotation, np.eye(3), atol=1e-12, rtol=0
        ):
            yield rotation


def _rotate(parts, matrix):
    # The +1 eigenvector also works for half turns, where the skew part vanishes.
    _, basis = np.linalg.eigh(matrix + matrix.T)
    axis = basis[:, -1]
    skew = matrix - matrix.T
    sine = axis @ np.array([skew[2, 1], skew[0, 2], skew[1, 0]]) / 2
    angle = math.atan2(sine, (np.trace(matrix) - 1) / 2)
    if abs(angle) > 1e-13:
        gmsh.model.occ.rotate(parts, 0, 0, 0, *axis, angle)


def search(root):
    occ = gmsh.model.occ
    first, v1, c1, m1, a = _read(root / "left.step")
    second, v2, c2, m2, b = _read(root / "right.step")
    policy = {"windows": [], "mode": "either", "minimum_change_mm3": 0}
    best = None
    attempts = 0
    failed = 0

    def trial(left, right, scale, rotation, offset):
        nonlocal attempts, best, failed
        attempts += 1
        try:
            row = measure(left, right, policy)
            if (
                row["status"] != "pass"
                or not math.isclose(row["before_mm3"], v1, rel_tol=1e-8)
                or not math.isclose(row["after_mm3"], v2 * scale**3, rel_tol=1e-8)
            ):
                raise ValueError("transformed mass mismatch")
        except Exception:  # noqa: BLE001 - count indeterminate trials, never infer identity
            failed += 1
            return False
        if best is None or row["iou"] > best["iou"]:
            best = {
                "scale": scale,
                "rotation": rotation.tolist(),
                "translation_mm": offset.tolist(),
                **row,
            }
        return row["symmetric_difference_mm3"] == 0

    if not trial(first, second, 1.0, np.eye(3), np.zeros(3)):
        scale = (v1 / v2) ** (1 / 3)
        # Even a tiny correction can matter for large parts when checking
        # zero residuals against independently integrated first moments.
        if scale != 1.0:
            second, _, _, _, _ = _read(root / "right.step", scale)
        occ.translate(first, *(-c1))
        occ.translate(second, *(-scale * c2))
        for rotation in _rotations(a, b):
            aligned = occ.copy(second)
            _rotate(aligned, rotation)
            if trial(first, aligned, scale, rotation, c1 - scale * (rotation @ c2)):
                break
    if best is None:
        raise ValueError("no verified overlap")
    return {
        "best": best,
        "attempts": attempts,
        "failed": failed,
        "ambiguous_axes": any(
            float(np.min(np.diff(m))) <= 1e-7 * m[-1] for m in (m1, m2)
        ),
    }


if __name__ == "__main__":
    work = Path("/work")
    gmsh.initialize([], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    try:
        (work / "result.json").write_text(json.dumps(search(work), allow_nan=False))
    finally:
        gmsh.finalize()
