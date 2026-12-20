"""Measure a V14 feature on an oriented MSH skin, closing on its attachment plane."""

import math
import subprocess
import tempfile
from collections import Counter
from hashlib import sha256
from pathlib import Path

import gmsh
import numpy as np

from .coverage_parts import component
from .isolation import ENV, kernel
from .local import margin
from .mesh import read_linear
from .run import write
from .strict import loads

EPS = 1e-7


def patch(points, skin, step):
    shape, op = step["shape"], step["op"]
    kind, x, y, z, *dims = shape
    expected, _ = component(shape, op)
    origin = np.array([x, y, z], float)
    axis = 2
    if kind == "sphere":
        # Only lateral spherical caps, outward along +Y in the design frame.
        axis = 1
        origin[1] += 2
    elif kind == "prism" and op == "cut":
        origin[2] += dims[1]
    elif kind == "frustum" and op == "cut":
        origin[2] += dims[2]
    elif kind not in ("torus", "prism", "frustum", "rotbox"):
        raise ValueError("unsupported attachment plane")
    on = np.abs(margin(points, shape)) <= EPS
    faces = skin[on[skin].all(axis=1)]
    # Cap triangles have zero flux about this origin. In particular the
    # central planar island of an annular groove is NOT part of the patch.
    faces = faces[(np.abs(points[faces, axis] - origin[axis]) > EPS).any(axis=1)]
    if not len(faces):
        raise ValueError("missing feature skin")
    uses = Counter(
        (int(a), int(b)) for t in faces for a, b in zip(t, np.roll(t, -1), strict=True)
    )
    boundary = [(i, j) for i, j in uses if (j, i) not in uses]
    if (
        not boundary
        or max(uses.values()) != 1
        or any(
            abs(points[i, axis] - origin[axis]) > EPS for pair in boundary for i in pair
        )
    ):
        raise ValueError("patch opening away from attachment plane")
    outgoing = dict(boundary)
    if len(outgoing) != len(boundary) or set(outgoing) != set(outgoing.values()):
        raise ValueError("broken attachment contour")
    loops = 0
    while outgoing:
        loops += 1
        i = next(iter(outgoing))
        while i in outgoing:
            i = outgoing.pop(i)
    if loops != (2 if kind == "torus" else 1):
        raise ValueError("unexpected number of attachment contours")
    a, b, c = (points[faces] - origin).transpose(1, 0, 2)
    measured = float(np.einsum("ij,ij->", a, np.cross(b, c)) / 6)
    if not math.isfinite(measured) or measured * expected <= 0:
        raise ValueError("inconsistent feature orientation")
    return {
        "triangles": len(faces),
        "loops": loops,
        "signed_mm3": measured,
        "expected_mm3": expected,
        "relative_error": abs(measured / expected - 1),
    }


def inspect(folder, job):
    path = folder / "part.msh"
    if sha256(path.read_bytes()).hexdigest() != job["mesh_sha256"]:
        raise ValueError("changed feature mesh")
    _, points, _, _, skin = read_linear(path, job["nodes"])
    if job["arm"] == "rotate_z90":
        points = points[:, [1, 0, 2]].copy()
        points[:, 1] *= -1
    elif job["arm"] == "translate_x100":
        points[:, 0] -= 100
    elif job["arm"] not in ("baseline", "seed_73"):
        raise ValueError("unknown placement")
    results = {}
    for step in job["steps"]:
        try:
            results[step["id"]] = patch(points, skin, step)
        except ValueError as exc:
            results[step["id"]] = {"error": str(exc)}
    return results


def measure(blob, nodes, case, trial):
    if sha256(blob).hexdigest() != trial["mesh_sha256"]:
        raise ValueError("unmatched feature mesh")
    job = {
        "nodes": nodes,
        "mesh_sha256": trial["mesh_sha256"],
        "arm": trial["arm"],
        "steps": [s for s in case["steps"] if s["id"] in ("relief", "feature")],
    }
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "part.msh").write_bytes(blob)
        write(work / "job.json", job)
        try:
            subprocess.run(
                kernel(work, "patch_volume"),
                env=ENV,
                check=True,
                timeout=45,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return loads((work / "result.json").read_bytes())
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            return {"error": type(exc).__name__}


if __name__ == "__main__":
    root = Path("/work")
    gmsh.initialize([], readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        write(
            root / "result.json", inspect(root, loads((root / "job.json").read_bytes()))
        )
    finally:
        gmsh.finalize()
