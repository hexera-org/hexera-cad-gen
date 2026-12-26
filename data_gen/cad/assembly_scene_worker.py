"""Extract identified members and render material sections in the installed frame."""

import sys
from pathlib import Path

import gmsh
import numpy as np

from .. import inspect
from ..recheck import stable_step
from ..strict import key, loads
from . import attachment, product_worker, slices, thread_install_worker

PARTS = ("hub", "plate", "shaft", "pin", "keeper", "upper_0", "bolt_0", "nut_0")
COLORS = {
    "hub": [51, 109, 162],
    "plate": [26, 146, 132],
    "shaft": [125, 141, 163],
    "pin": [217, 113, 32],
    "keeper": [240, 182, 32],
    "clip": [159, 48, 139],
}


def section(parts, axis, focus, width, keys):
    axes = slices.PLANES[axis]
    origin = np.array(focus)[list(axes)] - width / 2
    image = np.full((slices.SIDE, slices.SIDE, 3), 248, dtype=np.uint8)
    areas = {}
    for name in keys:
        faces = slices._cut(parts[name], axis, focus["xyz".index(axis)], origin, width)
        mask = slices._raster(faces, axes, origin, width / slices.SIDE)
        if not mask.any():
            raise ValueError("empty section member")
        image[mask] = COLORS[name]
        areas[name] = sum(gmsh.model.occ.getMass(*f) for f in faces)
    return image[::-1], areas


def challenge(parts, spec, kind):
    """Counterfactual section only. Never modify the source STEP."""
    occ = gmsh.model.occ
    parts = dict(parts)
    if kind == "shaft":
        spec = dict(spec, keys=[k for k in spec["keys"] if k != "pin"])
    elif kind == "keeper":
        from .coupling_worker import cylinders

        (wire,) = [
            row
            for row in cylinders(parts["keeper"])
            if row["axis"] == "y" and not row["inner"]
        ]
        x, z = wire["center"]
        parts["keeper"] = (3, occ.addCylinder(x, -6, z, 0, 12, 0, wire["diameter"] / 2))
    elif kind == "lug":
        (parts["plate"],) = occ.copy([parts["plate"]])
        occ.translate([parts["plate"]], 0, 0, 0.4)
    else:
        raise ValueError("invalid control")
    occ.synchronize()
    return section(parts, **spec)


def run(root, request):
    gmsh.initialize(["assembly-scene"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    m = gmsh.model
    occ = m.occ
    src = root / "assembly.step"
    if attachment.digest(src.read_bytes()) != request["sha256"]:
        raise ValueError("changed assembly")
    sig = request["signatures"]

    def reopen():
        gmsh.clear()
        occ.importShapes(str(src), format="step")
        occ.synchronize()
        return thread_install_worker.match(sig)

    result = {"request_id": key(request)}
    if "section" in request:
        spec = request["section"]
        parts = reopen()
        if "challenge" in request:
            pixels, areas = challenge(parts, spec, request["challenge"])
        else:
            pixels, areas = section(parts, **spec)
        pixels.tofile(root / "section.rgb")
        result["areas_mm2"] = areas
        return result
    members = {}
    # Remove a single member at a time in a fresh model. Never export the
    # construction stock or the pre-thread hardware as a finished part.
    for name in PARTS:
        parts = reopen()
        occ.remove([body for k, body in parts.items() if k != name], recursive=True)
        occ.synchronize()
        path = root / (name + ".step")
        gmsh.write(str(path))
        raw = stable_step(path.read_bytes())
        path.write_bytes(raw)
        facts = inspect.import_step(path)
        if (
            facts["solids"] != 1
            or facts["shells"] != 1
            or facts["edge_incidence_errors"]
            or facts["loose_entities"]
        ):
            raise ValueError("invalid exported part")
        product_worker.identify(m.getEntities(3), sig[name])
        members[name] = {
            "sha256": attachment.digest(raw),
            "volume_mm3": facts["volume_mm3"],
        }
    result["members"] = members
    return result


if __name__ == "__main__":
    root = Path("/work")
    (root / "scene.json").write_bytes(attachment.encode(run(root, loads(sys.argv[1]))))
