"""Rigid component placement; keep the original local feature history intact."""

import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from ..inspect import geometry_checks, inertia_matches
from ..isolation import ENV, kernel
from ..strict import key, loads
from . import attachment, critic, insertion, language


def vector(values, env):
    if not isinstance(values, list) or len(values) != 3:
        raise ValueError("expected three components")
    return [language.scalar(x, env, set()) for x in values]


def frame(item, env):
    if not isinstance(item, dict) or set(item) != {"offset_mm", "axis", "angle_deg"}:
        raise ValueError("invalid installation frame")
    axis = vector(item["axis"], env)
    length = math.hypot(*axis)
    angle = language.scalar(item["angle_deg"], env, set())
    if length < 1e-6 or abs(angle) > 360:
        raise ValueError("invalid installation rotation")
    return {
        "offset_mm": vector(item["offset_mm"], env),
        "axis": [v / length for v in axis],
        "pivot_mm": [0, 0, 0],
        "angle_deg": angle,
    }


def point(x, transforms):
    for pose in transforms:
        x = [
            a + b
            for a, b in zip(
                insertion.rotate_point(x, pose), pose["offset_mm"], strict=True
            )
        ]
    return x


def validate(local, actual, transforms):
    status, _ = geometry_checks(actual, actual["bounds"], {}, None)
    if (
        status != "pass"
        or any(local[k] != actual[k] for k in ("faces", "shells", "boundary_euler"))
        or any(
            not math.isclose(local[k], actual[k], rel_tol=1e-7, abs_tol=1e-6)
            for k in ("volume_mm3", "area_mm2")
        )
    ):
        raise ValueError("installation changed solid")
    if math.dist(point(local["center_mm"], transforms), actual["center_mm"]) > 1e-5:
        raise ValueError("misplaced centroid")
    # Transport the centroidal tensor, not just the principal moments. Using
    # direction vectors avoids subtracting two large translated positions.
    tensor = np.array(local["inertia_mm5"]).reshape(3, 3)
    for pose in transforms:
        rotation = np.array(
            [
                insertion.rotate_point(v, {**pose, "pivot_mm": [0, 0, 0]})
                for v in np.eye(3)
            ]
        ).T
        tensor = rotation @ tensor @ rotation.T
    if not inertia_matches({"inertia_mm5": tensor.ravel().tolist()}, actual):
        raise ValueError("misoriented inertia tensor")


def install(raw, transforms):
    local = attachment.extract(raw)[1]["measured_step"]
    request = {"source": attachment.digest(raw), "transforms": transforms}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "local.step").write_bytes(raw)
        subprocess.run(
            kernel(work, "cad.placement_worker", attachment.encode(request).decode()),
            check=True,
            timeout=45,
            env=ENV,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        report = loads(critic._artifact(work, "placement.json"))
        installed = critic._artifact(work, "installed.step")
    if report["request_id"] != key(request) or report[
        "step_sha256"
    ] != attachment.digest(installed):
        raise ValueError("unbound installed part")
    validate(local, report["facts"], transforms)
    return installed, report
