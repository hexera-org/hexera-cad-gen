"""Three-port search challenge. Reimport every coupon before sectioning or gauging."""

import math
import sys
from pathlib import Path

import gmsh
import numpy as np

from ..recheck import stable_step
from ..strict import key, loads
from . import assembly_scene_worker as scene
from . import attachment, coupling_worker, fit, slices

POSITIONS = ("clear", "left", "middle", "right")
PROFILES = {
    "bridge": (7.0, 1.85, 6.0),
    "floor": (7.5, 2.1, 6.6),
    "offset": (8.0, 2.25, 6.2),
}
PLANES = (-1.0, 0.0, 1.0)
FIELD = 28
SIDE = 560
REQUEST = {"suite": "port-search/1"}


def build(profile, target):
    pitch, r, h = PROFILES[profile]
    occ = gmsh.model.occ
    stock = (3, occ.addBox(-12.5, -4, 0, 25, 8, h))
    for position, x in zip(POSITIONS[1:], (-pitch, 0.0, pitch), strict=True):
        blocked = position == target
        z = 1.65 if blocked and profile == "floor" else -1.0
        drill = (3, occ.addCylinder(x, 0, z, 0, 0, 10, r))
        (stock,), _ = occ.cut([stock], [drill])
        if blocked and profile != "floor":
            # Offset intrusion leaves the central plane and the opposite
            # side of the passage untouched. Both ends remain open.
            if profile == "offset":
                plug = (3, occ.addBox(x - r - 0.2, 0.6, 2.5, 2 * r + 0.4, 2.4, 1.3))
            else:
                plug = (3, occ.addCylinder(x, 0, 2.4, 0, 0, 1.2, r + 0.2))
            (stock,), _ = occ.fuse([stock], [plug])
    occ.synchronize()
    return stock


def measure(path, profile):
    pitch, r, h = PROFILES[profile]
    gmsh.clear()
    occ = gmsh.model.occ
    (body,) = occ.importShapes(str(path), format="step")
    occ.synchronize()
    gauges = []
    for x in (-pitch, 0.0, pitch):
        g = coupling_worker.gauge((x, 0, -1), (0, 0, 10), r - 0.1, {"stock": body})[
            "stock"
        ]
        if fit.verdict(g, 0) not in ("clear", "interference"):
            raise ValueError("unresolved port gauge")
        gauges.append(g)
    panel = np.full((SIDE, SIDE, 3), 248, np.uint8)
    for i, y in enumerate(PLANES):
        rgb, _ = scene.section({"hub": body}, "y", [0, y, h / 2], FIELD, ["hub"], SIDE)
        # Identical physical field for every location and every target.
        start = 4 + 184 * i
        panel[start : start + 184] = rgb[188:372]
    return occ.getMass(*body), gauges, slices.png(panel)


def run(root, request):
    if request != REQUEST:
        raise ValueError("unsupported port challenge")
    gmsh.initialize(["port-search"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    rows = []
    for profile in PROFILES:
        for target in POSITIONS:
            gmsh.clear()
            stock = build(profile, target)
            volume = gmsh.model.occ.getMass(*stock)
            path = root / f"part-{len(rows):02}.step"
            gmsh.write(str(path))
            raw = stable_step(path.read_bytes())
            path.write_bytes(raw)
            actual, gauges, png = measure(path, profile)
            if not math.isclose(actual, volume, rel_tol=1e-7):
                raise ValueError("changed port solid")
            path.with_suffix(".png").write_bytes(png)
            rows.append(
                {
                    "profile": profile,
                    "sha256": attachment.digest(raw),
                    "image_sha256": attachment.digest(png),
                    "volume_mm3": actual,
                    "gauges": gauges,
                }
            )
    return {"request_id": key(request), "rows": rows}


if __name__ == "__main__":
    root = Path("/work")
    (root / "ports.json").write_bytes(attachment.encode(run(root, loads(sys.argv[1]))))
